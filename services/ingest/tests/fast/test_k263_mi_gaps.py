"""K-263 Michigan feed gaps without long runs (decision 0342).

Every payload comes from tests/fixtures/mi_legislature (rule 14), shaped by the helpers of
test_k111_mi_db. Checked here: a late poll recovers the gap by reading each queued bill's
history only, and reads in full only the bill whose history changed; a sweep larger than the
run's budget stops at it and the next run goes on from the saved queue, reading each bill once;
and a thousand failed bills cannot make one run long, because they are retried a few a run, in
turn.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from kestrel_ingest.adapters.mi_legislature import live
from kestrel_ingest.pipeline.raw_store import LocalRawStore

from fast.kit import assert_changes, assert_idempotent, assert_silent_backfill, count
from fast.test_k111_mi_db import (
    FEED_BILLS,
    NOW,
    cursor,
    hb4135_before,
    in_session,
    routes,
    run,
)

BUILD = "Thu, 26 Nov 2026 20:01:00 GMT"
HB4135_EVENTS = (
    [("HB 4135", "action.added")] * 7
    + [("HB 4135", "bill.enacted")]
    + [("HB 4135", "stage.changed")] * 2
    + [("HB 4135", "version.added")] * 3
)


def _before_and_build(conn: Any, store: LocalRawStore) -> None:
    """A backfill with HB 4135 before the House concurred, then a feed build at 20:02 UTC that
    names the 14 bills (still as before), so each is recent and its history hash is known."""
    in_session(conn)
    before = {"2025-HB-4135": hb4135_before()}
    assert_silent_backfill(conn, run(conn, routes(FEED_BILLS, override=before), store, NOW))
    build = routes(FEED_BILLS, built=BUILD, override=before)
    built = run(conn, build, store, NOW + timedelta(minutes=2))
    assert_idempotent(conn, built)
    assert set(cursor(conn)["history"]) == set(FEED_BILLS)


def test_a_gap_is_recovered_from_the_histories_alone(conn: Any, store: LocalRawStore) -> None:
    """The next poll comes 10 minutes late. The feed is unchanged (a 304), but a build may have
    come and gone. HB 4135 concurred in that gap. The run reads each recent bill's history (one
    call), finds only HB 4135's changed, reads its three other calls, and writes its events."""
    _before_and_build(conn, store)
    late = routes(FEED_BILLS, built=BUILD)
    result = run(conn, late, store, NOW + timedelta(minutes=12))
    assert result.status == "succeeded", result.errors
    assert result.counts["feed_gap"] == 1 and result.counts["feed_unchanged"] == 1
    assert result.counts["sweep_bills"] == 14 and result.counts["sweep_probed"] == 14
    assert result.counts["sweep_unchanged"] == 13 and result.counts["sweep_read"] == 1
    assert_changes(conn, result, HB4135_EVENTS)
    # One feed read, two listings, 14 histories, HB 4135's other three calls and its bill page
    # (K-478); a full sweep would have been 1 + 2 + 5 * 14 = 73.
    assert result.counts["requests"] == 1 + 2 + 14 + 4  # with the bill page (K-478)
    # Unchanged histories are like a 304: nothing is stored but the two listings and HB 4135's
    # four payloads, the history it read first among them, and its bill page (K-478).
    assert (
        count(conn, "select count(*) from ingest.raw_objects where run_id = %s", result.run_id)
        == 2 + 5
    )
    saved = cursor(conn)
    assert saved["queue"] == [] and saved["sweep_pending"] is False
    # The next on-time poll reads only the feed.
    assert run(conn, late, store, NOW + timedelta(minutes=14)).counts["requests"] == 1


def test_a_capped_sweep_resumes_where_it_stopped(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The next day's sweep reads the 14 recent bills in full. With room for 5 bills a run, it
    reads 5, 5, then 4, each run going on from the saved queue, and no bill twice."""
    _before_and_build(conn, store)
    monkeypatch.setattr(live, "SWEEP_BUDGET", 5 * live.FULL_CALLS)
    http = routes(FEED_BILLS, built=BUILD)
    day = NOW + timedelta(days=1)
    reads, queues = [], []
    for minutes in (0, 2, 4):
        result = run(conn, http, store, day + timedelta(minutes=minutes))
        assert result.status == "succeeded", result.errors
        # The feed, the listings on the first run only, and at most the budget.
        assert result.counts["requests"] <= 1 + 2 + live.SWEEP_BUDGET
        reads.append(result.counts["sweep_read"])
        queues.append(cursor(conn)["queue"])
        if minutes == 0:
            assert_changes(conn, result, HB4135_EVENTS)  # HB 4135 sorts first
            assert result.counts["requests"] == 1 + 2 + 5 * 5  # with the bill page (K-478)
        else:
            assert_idempotent(conn, result)
            assert result.counts["sweep_bills"] == 0  # no new sweep: the queue goes on
    assert reads == [5, 5, 4]
    assert [len(q) for q in queues] == [9, 4, 0]
    assert set(queues[0]) >= set(queues[1]) >= set(queues[2])
    # Done: the next poll reads only the feed.
    assert run(conn, http, store, day + timedelta(minutes=6)).counts["requests"] == 1


def test_failed_bills_are_retried_a_few_a_run_in_turn(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A build whose 14 histories all changed shape fails all 14. With room for 4 retries a run,
    the next runs retry 4, 4, 4 and 2, in bill order, and every bill is read again."""
    in_session(conn)
    assert_silent_backfill(conn, run(conn, routes(FEED_BILLS), store, NOW))
    broken = {b: {"history": b"<html>Service unavailable</html>"} for b in FEED_BILLS}
    failed = run(conn, routes(FEED_BILLS, built=BUILD, override=broken), store, NOW)
    assert len(failed.errors) == 14 and len(cursor(conn)["retry"]) == 14
    monkeypatch.setattr(live, "RETRY_PER_RUN", 4)
    fixed = routes(FEED_BILLS, built=BUILD)
    sizes = []
    for step in range(1, 5):
        result = run(conn, fixed, store, NOW + timedelta(minutes=2 * step))
        assert result.status == "succeeded", result.errors
        assert result.counts["requests"] == 1 + 5 * result.counts["bills"]  # with the page
        sizes.append(result.counts["bills"])
    assert sizes == [4, 4, 4, 2]
    assert cursor(conn)["retry"] == {} and cursor(conn)["retry_after"] is None
