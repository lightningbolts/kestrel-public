"""Independent poll loops use the normal queue handlers."""

from unittest.mock import Mock

import pytest
from kestrel_ingest import jobs
from kestrel_ingest.alerts import __main__ as dispatcher
from kestrel_ingest.text import search_index


def test_purge_runs_without_matching_or_sending(monkeypatch: pytest.MonkeyPatch) -> None:
    purge = Mock(return_value={"sent": 1})
    monkeypatch.setattr(dispatcher.purge, "run", purge)
    conn = object()
    assert dispatcher.run_once(conn, "purge") == {"purge_sent": 1}
    purge.assert_called_once_with(conn)


@pytest.mark.parametrize("only", ["match", "send"])
def test_each_loop_runs_only_its_own_role(monkeypatch: pytest.MonkeyPatch, only: str) -> None:
    calls: list[str] = []
    monkeypatch.setattr(
        dispatcher, "run_matches", lambda c, s=None, **kw: calls.append("match") or {}
    )
    monkeypatch.setattr(dispatcher.holds, "release_in_app", lambda c: calls.append("send") or 0)
    monkeypatch.setattr(dispatcher.send, "send_due", lambda c: {})
    monkeypatch.setattr(dispatcher.slack_send, "send_due", lambda c: {})
    monkeypatch.setattr(dispatcher.purge, "run", lambda c: calls.append("purge") or {})
    monkeypatch.setattr(dispatcher.rule_match, "match_pending", lambda c: 0)
    monkeypatch.setattr(dispatcher.rule_send, "send_due", lambda c: {})
    dispatcher.run_once(object(), only)
    assert calls == [only]


def test_a_match_pass_stops_at_the_loop_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    # Check the deadline at the queue boundary, independent of the claim strategy.
    claim = Mock()
    monkeypatch.setattr(jobs, "claim", claim)
    monkeypatch.setattr(jobs, "claim_batch", claim)
    monkeypatch.setattr(dispatcher.rule_match, "match_pending", lambda c: 0)
    assert dispatcher.run_once(object(), "match", lambda: True) == {}
    claim.assert_not_called()


def test_index_polls_after_idle_and_drains_without_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    from kestrel_ingest.text import worker

    elapsed = 0.0
    seen: list[float] = []
    poll = jobs.poll

    def sleep(seconds: float) -> None:
        nonlocal elapsed
        elapsed += seconds

    def index(*args: object, **kwargs: object) -> dict[str, int]:
        seen.append(elapsed)
        return {"done": 1} if len(seen) == 2 else {}

    monkeypatch.setattr(worker, "leased", lambda url: Mock())
    monkeypatch.setattr(worker, "_normalizer_url", lambda: "fixture")
    monkeypatch.setattr(worker, "_store", Mock())
    monkeypatch.setattr(search_index, "run_jobs", index)
    monkeypatch.setattr(
        jobs,
        "poll",
        lambda run, duration: poll(run, duration=duration, clock=lambda: elapsed, sleep=sleep),
    )
    assert search_index.main(["--jobs", "--for", "2"]) == 0
    assert seen == [0, 1, 1, 2]


def test_a_pass_with_only_zero_counts_is_idle() -> None:
    elapsed = 0.0
    passes = 0

    def sleep(seconds: float) -> None:
        nonlocal elapsed
        elapsed += seconds

    def run() -> dict[str, int]:
        nonlocal passes
        passes += 1
        return {"purge_sent": 0}

    jobs.poll(run, duration=3, clock=lambda: elapsed, sleep=sleep)
    assert passes == 4


def test_match_pass_never_exceeds_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(dispatcher, "MATCH_PASS", 2)
    job = jobs.Job(1, "match_event", {"event_id": 1}, 1, 6)
    monkeypatch.setattr(jobs, "claim", Mock(return_value=job))
    monkeypatch.setattr(jobs, "claim_batch", lambda c, k, w, n, **kw: [job] * n)
    run = Mock()
    monkeypatch.setattr(dispatcher.match, "match_events", run)
    monkeypatch.setattr(dispatcher.rule_match, "match_pending", lambda c: 0)
    conn = Mock()
    conn.cursor.return_value.rowcount = 2
    assert dispatcher.run_once(conn, "match") == {"match_done": 2}
    run.assert_called_once_with(conn, [1, 1])
