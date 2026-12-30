"""Text jobs that a worker never finishes, and two workers on one bill at once (K-12 review).

* A worker that dies after it claims a job leaves it 'running'. Once its lease runs out, the next
  claim takes it again as a new attempt, or marks it dead when it has used max_attempts, and the
  old worker can no longer complete it.
* Two workers that publish two versions of one bill at the same moment still store the diff
  between them.
* A run that leaves a retry pending is partial, not succeeded.
"""

from __future__ import annotations

import json
import threading
import time
from datetime import timedelta
from typing import Any

from kestrel_ingest.jobs import claim, complete, fail
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import start_run
from kestrel_ingest.text.fetch import fetch_text
from kestrel_ingest.text.worker import run
from wa_wslws.conftest import connect

from .conftest import FixtureFetcher
from .test_text_jobs import _load_bill, _rows, _versions


def _job(conn: Any, max_attempts: int = 6) -> int:
    [(job_id,)] = _rows(
        conn,
        "insert into ingest.jobs (kind, payload, max_attempts) values ('fetch_text', %s::jsonb, %s)"
        " returning id",
        (json.dumps({"version_id": "x"}), max_attempts),
    )
    return int(job_id)


def _expire(conn: Any, job_id: int) -> None:
    _rows(
        conn,
        "update ingest.jobs set locked_at = now() - interval '2 hours' where id = %s returning id",
        (job_id,),
    )


def test_a_job_whose_worker_died_is_taken_again_after_its_lease(conn: Any) -> None:
    job_id = _job(conn)
    first = claim(conn, ["fetch_text"], "worker-a")
    assert first is not None and first.id == job_id and first.attempts == 1
    # Worker A dies here. While its lease holds, nobody else takes the job.
    assert claim(conn, ["fetch_text"], "worker-b") is None

    _expire(conn, job_id)
    second = claim(conn, ["fetch_text"], "worker-b")
    assert second is not None and second.id == job_id and second.attempts == 2
    assert _rows(conn, "select status, locked_by from ingest.jobs where id = %s", (job_id,)) == [
        ("running", "worker-b")
    ]

    # Worker A comes back late: it can neither complete nor fail the job B now holds.
    assert complete(conn, first) == "lost"
    assert fail(conn, first, "late") == "lost"
    assert _rows(conn, "select status, attempts from ingest.jobs where id = %s", (job_id,)) == [
        ("running", 2)
    ]
    assert complete(conn, second) == "done"
    assert _rows(conn, "select status from ingest.jobs where id = %s", (job_id,)) == [("done",)]


def test_an_expired_job_on_its_last_attempt_is_dead(conn: Any) -> None:
    job_id = _job(conn, max_attempts=1)
    assert claim(conn, ["fetch_text"], "worker-a") is not None
    _expire(conn, job_id)
    assert claim(conn, ["fetch_text"], "worker-b") is None
    [(status, attempts, error, finished)] = _rows(
        conn,
        "select status, attempts, last_error, finished_at is not null from ingest.jobs"
        " where id = %s",
        (job_id,),
    )
    assert (status, attempts, finished) == ("dead", 1, True)
    assert "lease expired" in error


def test_a_short_lease_is_honored(conn: Any) -> None:
    job_id = _job(conn)
    assert claim(conn, ["fetch_text"], "worker-a") is not None
    assert claim(conn, ["fetch_text"], "worker-b", lease=timedelta(hours=1)) is None
    again = claim(conn, ["fetch_text"], "worker-b", lease=timedelta(0))
    assert again is not None and again.id == job_id


def _queued(conn: Any, kind: str, priority: int, run_after: str = "now()") -> int:
    [(job_id,)] = _rows(
        conn,
        "insert into ingest.jobs (kind, payload, priority, run_after)"
        f" values (%s, '{{}}'::jsonb, %s, {run_after}) returning id",
        (kind, priority),
    )
    return int(job_id)


def test_claim_order_runs_across_kinds_and_expired_leases(conn: Any) -> None:
    # The claim picks expired leases and each kind's due jobs apart (migration 0026), and must
    # still take them in one order: priority, then run_after, then id.
    kinds = ["summarize", "related_bills"]
    later = _queued(conn, "related_bills", 6)
    _queued(conn, "summarize", 5, "now() + interval '1 hour'")  # not due yet
    first = _queued(conn, "summarize", 5, "now() - interval '1 minute'")
    _queued(conn, "fetch_text", 1)  # a kind this worker does not handle

    job = claim(conn, kinds, "worker-a")
    assert job is not None and job.id == first
    # Worker A dies. Its expired job, of a higher priority, comes before the due one.
    _expire(conn, first)
    again = claim(conn, kinds, "worker-b")
    assert again is not None and again.id == first and again.attempts == 2
    nxt = claim(conn, kinds, "worker-b")
    assert nxt is not None and nxt.id == later
    assert claim(conn, kinds, "worker-b") is None


class _PauseOnFirstRead(LocalRawStore):
    """Blocks the first read of another version's text by the thread named `who`, which
    fetch_text does inside its transaction, after it has written its own version's text."""

    def __init__(self, base: LocalRawStore, who: str) -> None:
        super().__init__(base.root)
        self.who = who
        self.inside = threading.Event()
        self.go_on = threading.Event()

    def get(self, key: str) -> bytes:
        if threading.current_thread().name == self.who and not self.inside.is_set():
            self.inside.set()
            assert self.go_on.wait(30)
        return super().get(key)


def test_two_versions_published_at_once_still_get_their_diff(
    conn: Any, store: LocalRawStore, scratch_db: str
) -> None:
    _load_bill(conn, store)
    versions = _versions(conn)
    first, a_version, b_version = versions["1128"], versions["1128-S"], versions["1128-S2"]
    run_id = start_run(conn, "bill-text", None, "live")
    fetcher = FixtureFetcher()
    assert fetch_text(conn, store, fetcher, run_id, first).fetched

    paused = _PauseOnFirstRead(store, who="worker-a")
    conn_a, conn_b, watcher = connect(scratch_db), connect(scratch_db), connect(scratch_db)
    errors: list[BaseException] = []

    def work(c: Any, version_id: str) -> None:
        try:
            fetch_text(c, paused, FixtureFetcher(), run_id, version_id)
        except BaseException as e:  # surfaced below
            errors.append(e)

    a = threading.Thread(target=work, args=(conn_a, a_version), name="worker-a")
    b = threading.Thread(target=work, args=(conn_b, b_version), name="worker-b")
    try:
        a.start()
        assert paused.inside.wait(60)  # A has written its text and not committed
        b.start()
        # B should now wait on A's per-bill lock. Without the lock it would finish on its own,
        # having missed A's uncommitted text; either way, let A go on after a bounded wait.
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and b.is_alive():
            waiting = _rows(
                watcher, "select count(*) from pg_locks where locktype = 'advisory' and not granted"
            )
            if waiting[0][0]:
                break
            time.sleep(0.05)
        paused.go_on.set()
        a.join(60)
        b.join(60)
    finally:
        paused.go_on.set()
        for c in (conn_a, conn_b, watcher):
            c.close()
    assert not errors, errors

    stored = _rows(conn, "select from_version_id, to_version_id from core.bill_version_diffs")
    pairs = {(str(f), str(t)) for f, t in stored}
    # Each version gets its neighbours (decision 0050): B, published second, sees A's text.
    assert {(first, a_version), (a_version, b_version)} <= pairs


def test_a_run_with_a_retry_waiting_is_partial(conn: Any, store: LocalRawStore) -> None:
    _load_bill(conn, store)

    class Missing(FixtureFetcher):
        def get(self, url: str) -> Any:
            resp = super().get(url)
            if url.endswith("1128.pdf"):
                return resp.__class__(url, 503, "text/plain", b"try later")
            return resp

    counts = run(conn, store, Missing(), None)
    assert counts.get("pending") == 1 and not counts.get("dead")
    assert _rows(
        conn, "select status from ingest.runs where adapter = 'bill-text' order by id desc limit 1"
    ) == [("partial",)]
