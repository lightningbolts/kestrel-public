"""K-897: the scheduled text worker leaves fetches to the fleet and stops at its budget."""

from typing import Any
from unittest.mock import Mock

import pytest
from kestrel_ingest import jobs
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.text import worker

from .conftest import FixtureFetcher
from .test_text_jobs import _load_bill, _rows


def test_budget_releases_claim_crossing_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    now = 0.0

    def claim(*args: Any, **kwargs: Any) -> jobs.Job:
        nonlocal now
        now += 450
        return jobs.Job(int(now), "diff_versions", {}, 1, 6)

    handler = Mock()
    release = Mock(return_value=1)
    monkeypatch.setattr(worker, "monotonic", lambda: now)
    monkeypatch.setattr(worker, "start_run", Mock(return_value=1))
    monkeypatch.setattr(worker, "finish_run", Mock())
    monkeypatch.setattr(
        worker, "handlers", lambda *args: {"diff_versions": handler, "fetch_text": Mock()}
    )
    monkeypatch.setattr(jobs, "claim", claim)
    monkeypatch.setattr(jobs, "complete", Mock(return_value="done"))
    monkeypatch.setattr(jobs, "release_many", release)
    monkeypatch.setattr(worker.after_enactment, "record_due_dates", Mock(return_value=0))
    conn = Mock()
    counts = worker.run(conn, Mock(), Mock(), None, no_fetch=True, limit=3)
    assert counts == {"done": 1, "released": 1}
    handler.assert_called_once_with(jobs.Job(450, "diff_versions", {}, 1, 6))
    release.assert_called_once_with(conn, [jobs.Job(900, "diff_versions", {}, 1, 6)])


def test_scheduled_worker_leaves_fetches(conn: Any, store: LocalRawStore) -> None:
    _load_bill(conn, store)
    fetcher = FixtureFetcher()
    worker.run(conn, store, fetcher, None, no_fetch=True)
    assert not fetcher.requests
    assert set(
        _rows(conn, "select status, attempts from ingest.jobs where kind = 'fetch_text'")
    ) == {("pending", 0)}


def test_progress_does_not_need_a_job_to_finish(capsys: pytest.CaptureFixture[str]) -> None:
    finished = Mock()
    finished.wait.side_effect = [False, False, True]
    worker.progress("text jobs", lambda: {"done": 4}, finished)
    assert [c.args for c in finished.wait.call_args_list] == [(300,)] * 3
    assert capsys.readouterr().out.splitlines() == ["text jobs progress: {'done': 4}"] * 2


def test_stop_during_prior_booking_never_sends() -> None:
    from kestrel_ingest.text.fleet import Fleet, Site, _Stopped

    clock = Mock()
    clock.monotonic.return_value = 0.0
    fleet = Fleet(Mock(), Mock(), clock=clock, fetcher_for=lambda *_: FixtureFetcher())
    site = Site(fleet, "booked.example")
    site.grant(600, 61)
    clock.sleep.side_effect = lambda seconds: fleet.stopping.set()
    with pytest.raises(_Stopped):
        site.pace()
    assert clock.sleep.call_args.args[0] <= 1


def test_hostless_fetches_are_settled_by_the_scheduled_worker(
    conn: Any, store: LocalRawStore
) -> None:
    # The fleet claims by host, so a fetch_text job whose host key is missing would wait forever.
    _load_bill(conn, store)
    ids = [
        i
        for (i,) in _rows(conn, "select id from ingest.jobs where kind = 'fetch_text' order by id")
    ]
    assert len(ids) > 1
    _rows(conn, "update ingest.jobs set host = null where id = %s returning id", (ids[0],))
    worker.run(conn, store, FixtureFetcher(), None, no_fetch=True, no_related=True)
    state = dict(
        (i, (s, a))
        for i, s, a in _rows(
            conn, "select id, status, attempts from ingest.jobs where kind = 'fetch_text'"
        )
    )
    assert state[ids[0]] != ("pending", 0)
    assert {state[i] for i in ids[1:]} == {("pending", 0)}


def test_budget_still_records_due_dates_and_skips_the_rebuild(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[set[str]] = []
    real = worker.run_pending

    def spy(c: Any, handlers: dict[str, Any], **kw: Any) -> dict[str, int]:
        seen.append(set(handlers))
        return real(c, handlers, **kw)

    monkeypatch.setattr(worker, "run_pending", spy)
    monkeypatch.setattr(worker.after_enactment, "record_due_dates", Mock(return_value=2))
    counts = worker.run(
        conn, store, FixtureFetcher(), None, no_fetch=True, no_related=True, budget_minutes=0
    )
    assert counts.get("date_events") == 2
    assert seen and all("related_bills" not in s and "fetch_text" not in s for s in seen)


def test_sites_with_only_later_jobs_do_not_crowd_out_due_work(conn: Any) -> None:
    from .test_fleet import _job

    later = [_job(conn, host) for host in ("a.example", "b.example")]
    _rows(
        conn,
        "update ingest.jobs set run_after = now() + interval '1 day' where id = any(%s)"
        " returning id",
        (later,),
    )
    due = _job(conn, "z.example")
    claimed = jobs.claim_host_blocks(conn, "fleet", hosts=1, size=5)
    assert [h.job.id for h in claimed] == [due]


def test_compare_jobs_run_before_a_main_pass_that_spends_the_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = 0.0
    queued = {"compare_bills": [jobs.Job(1, "compare_bills", {}, 0, 6)]}
    queued["summarize"] = [jobs.Job(i, "summarize", {}, 0, 6) for i in range(2, 6)]

    def claim(conn: Any, kinds: Any, *args: Any, **kwargs: Any) -> jobs.Job | None:
        for kind in kinds:
            if queued.get(kind):
                return queued[kind].pop(0)
        return None

    def slow(job: jobs.Job) -> None:
        nonlocal now
        now += 20 * 60

    compared = Mock()
    monkeypatch.setattr(worker, "monotonic", lambda: now)
    monkeypatch.setattr(worker, "start_run", Mock(return_value=1))
    monkeypatch.setattr(worker, "finish_run", Mock())
    monkeypatch.setattr(worker, "handlers", lambda *args: {"summarize": slow, "fetch_text": Mock()})
    monkeypatch.setattr(worker, "compare_handlers", lambda *args: {"compare_bills": compared})
    monkeypatch.setattr(worker.after_enactment, "record_due_dates", Mock(return_value=0))
    monkeypatch.setattr(jobs, "claim", claim)
    monkeypatch.setattr(jobs, "complete", Mock(return_value="done"))
    worker.run(Mock(), Mock(), Mock(), Mock(), no_fetch=True, compare_limit=10, detail_limit=0)
    compared.assert_called_once()
    assert len(queued["summarize"]) == 3  # the budget ended the main pass after one job
