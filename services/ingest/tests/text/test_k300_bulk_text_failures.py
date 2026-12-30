"""K-300 (decision 0375): the text jobs' two production faults of 2026-11-30.

* A text publish kept a reader's requested diff by finding its diff_versions job, a check that
  read all of ingest.jobs on every publish. The check now reads the jobs_diff_versions index.
* A fetch job whose version's URL moved went back to pending through a join on the version id
  cast to text, which read all of core.bill_versions on every call. It now joins by key.
* A bulk text run whose database statement failed (Hawaii's, past the statement timeout) died in
  the aborted transaction: the run row lost the reason, and the states after it did not run.
  The run is now closed as failed with the reason, and the next state still runs.
"""

from __future__ import annotations

from typing import Any

import pytest
from kestrel_ingest.jobs import REQUEUE_MOVED, Job, requeue_moved
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.text import listings
from kestrel_ingest.text.fetch import DROP_NEIGHBOUR_DIFF
from kestrel_ingest.text.listings import STATES

from .test_k249_listings import Site
from .test_text_jobs import _load_bill, _rows, _versions


def test_the_requested_diff_check_reads_the_index_not_every_job(conn: Any) -> None:
    cur = conn.cursor()
    cur.execute("set local enable_seqscan = off")
    f, t = "01a2050d-7d34-7134-8c3e-a6bfc2798bfb", "01a20588-e858-71f2-b2a9-2c61bd6f8035"
    cur.execute("explain " + DROP_NEIGHBOUR_DIFF, (f, t, f"diff_versions:{f}:{t}"))
    plan = "\n".join(r[0] for r in cur.fetchall())
    conn.rollback()
    assert "jobs_diff_versions" in plan, plan
    assert "Seq Scan on jobs" not in plan, plan


def test_a_moved_version_puts_its_claimed_job_back_with_the_new_host(
    conn: Any, store: LocalRawStore
) -> None:
    _load_bill(conn, store)
    moved, kept = list(_versions(conn).values())[:2]
    cur = conn.cursor()
    cur.execute(
        "update ingest.jobs set status = 'running', attempts = 1, locked_by = 'w',"
        " locked_at = now()"
        " where kind = 'fetch_text' and dedupe_key = any(%s::text[])"
        " returning id, payload ->> 'version_id', payload",
        ([f"fetch_text:{moved}", f"fetch_text:{kept}"],),
    )
    jobs = {r[1]: Job(int(r[0]), "fetch_text", r[2], 1, 5) for r in cur.fetchall()}
    cur.execute(
        "select id::text, url from core.bill_versions where id = any(%s::uuid[])", ([moved, kept],)
    )
    urls = dict(cur.fetchall())
    cur.execute(
        "update core.bill_versions set url = 'https://moved.example.org/1128.pdf' where id = %s",
        (moved,),
    )
    conn.commit()

    back = requeue_moved(conn, [(jobs[moved], urls[moved]), (jobs[kept], urls[kept])])

    assert back == {jobs[moved].id}
    rows = dict(
        (r[0], r[1:])
        for r in _rows(
            conn,
            "select id, status, attempts, host from ingest.jobs where id = any(%s::bigint[])",
            ([jobs[moved].id, jobs[kept].id],),
        )
    )
    assert rows[jobs[moved].id] == ("pending", 0, "moved.example.org")
    assert rows[jobs[kept].id][0] == "running"


def test_the_moved_version_join_reads_the_version_by_key(conn: Any) -> None:
    cur = conn.cursor()
    cur.execute("set local enable_seqscan = off")
    cur.execute("explain " + REQUEUE_MOVED, ([1], [1], ["x"]))
    plan = "\n".join(r[0] for r in cur.fetchall())
    conn.rollback()
    assert "Seq Scan on bill_versions" not in plan, plan


def test_a_failed_statement_closes_the_run_with_its_reason(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    _load_bill(conn, store)

    def timed_out(c: Any, urls: list[str]) -> dict[str, Any]:
        c.cursor().execute("select 1 / 0")  # aborts the transaction, as a statement timeout does
        raise AssertionError("unreachable")

    monkeypatch.setattr(listings, "_last_fetched", timed_out)
    with pytest.raises(Exception, match="division by zero"):
        listings.sync(conn, store, STATES["wa"], Site())

    runs = _rows(
        conn, "select status, errors::text from ingest.runs where adapter = 'bulk-text-wa'"
    )
    assert len(runs) == 1 and runs[0][0] == "failed"
    assert "division by zero" in runs[0][1]


def test_a_state_that_fails_does_not_stop_the_next(monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[str] = []

    def sync(conn: Any, store: Any, state: Any, http: Any, ftp: Any, **kw: Any) -> Any:
        ran.append(state.code)
        if state.code == "hi":
            raise RuntimeError("statement timeout")
        return listings.Counts()

    monkeypatch.setattr(listings, "sync", sync)
    status = listings.run_states(None, None, None, None, ["hi", "mi"], minutes=1)  # type: ignore[arg-type]
    assert ran == ["hi", "mi"]
    assert status == 1
