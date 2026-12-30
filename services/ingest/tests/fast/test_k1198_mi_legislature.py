"""K-1198 Michigan: the sweep does not feed itself (decision 0974).

A run that worked the sweep queue took about 300 seconds, so the next start looked like a feed
gap, queued the same bills again, and read each in full because one flag covered the whole queue.
Now each bill carries its own mark, and a run's share of the queue is small enough that the next
start is not a gap. Checked here on the K-111 payloads, with starts spaced as the poller spaces
them (2 minutes after the last run ended): the daily sweep reads each bill in full once and makes
no gap; a real gap adds history reads and never a second full read; the queue drains even on a
site so slow that every start is a gap; a cursor saved before this change goes on; and a run
killed between a commit and its save loses no queued bill. On a Legislature's last day, when what
is left in the queue is lost, a run does as much as it did before.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from kestrel_ingest.adapters.mi_legislature import live
from kestrel_ingest.adapters.mi_legislature.live import State
from kestrel_ingest.adapters.mi_legislature.parse import MI, SOURCE, listing_url
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import save_cursor

from fast.kit import ReplayHttp, assert_changes, assert_idempotent, run_events
from fast.test_k111_mi_db import (
    FEED_BILLS,
    NOW,
    cursor,
    hb4135_before,
    in_session,
    listing,
    read,
    routes,
    run,
    unwrap,
    wrapped,
)
from fast.test_k263_mi_gaps import BUILD, HB4135_EVENTS, _before_and_build

DAY = NOW + timedelta(days=1)
WAIT = timedelta(minutes=2)  # the poller's, from the end of a run to the next start
BEFORE = {"2025-HB-4135": hb4135_before()}


def site(override: Any = None) -> ReplayHttp:
    return routes(FEED_BILLS, built=BUILD, override=override)


def starts(conn: Any, store: LocalRawStore, n: int, each: float) -> list[tuple[int, int, int]]:
    """`n` starts from DAY on, at `each` seconds a request. Per start: the bills read in full,
    the histories read first, and whether it was a gap."""
    now, out = DAY, []
    for _ in range(n):
        result = run(conn, site(BEFORE), store, now)
        assert_idempotent(conn, result)
        c = result.counts
        out.append((c["sweep_read"], c["sweep_probed"], c["feed_gap"]))
        assert set(cursor(conn)["full"]) <= set(cursor(conn)["queue"])
        now += timedelta(seconds=c["requests"] * each) + WAIT
    return out


def test_a_run_of_the_queue_ends_well_inside_the_gap() -> None:
    """The feed, the two listings, a whole budget and a feed build of 14 bills, at production's
    1.25 seconds a request, and then the poller's wait."""
    requests = 1 + 2 + live.SWEEP_BUDGET + 14 * live.FULL_CALLS
    assert timedelta(seconds=1.25 * requests) + WAIT < live.GAP


def test_the_daily_sweep_reads_each_bill_once_and_makes_no_gap(
    conn: Any, store: LocalRawStore
) -> None:
    """14 bills at 12 a run: two runs. The first start is a day after the last, so it is a gap."""
    _before_and_build(conn, store)
    assert starts(conn, store, 4, 1.25) == [(12, 0, 1), (2, 0, 0), (0, 0, 0), (0, 0, 0)]


def test_a_slow_site_adds_history_reads_only_and_the_queue_drains(
    conn: Any, store: LocalRawStore
) -> None:
    """At 10 seconds a request the first runs last over 10 minutes, so the next starts are gaps.
    Each adds the 14 bills once more, to be read history first; before K-1198 each read them all
    in full again. Those runs are short, so the starts after them are on time."""
    _before_and_build(conn, store)
    seen = starts(conn, store, 6, 10.0)
    assert sum(full for full, _, _ in seen) == 14
    assert seen[:2] == [(12, 0, 1), (2, 12, 1)]
    assert seen[-1] == (0, 0, 0) and cursor(conn)["queue"] == []


def test_a_real_gap_while_the_daily_sweep_waits_repeats_no_full_read(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The daily sweep has read 5 of 14 when the poller stops for 12 minutes, and HB 4135, one of
    the 5, concurs in that time. The next starts read the 9 waiting bills in full and the other 5
    history first, which finds HB 4135."""
    _before_and_build(conn, store)
    with monkeypatch.context() as m:
        m.setattr(live, "SWEEP_BUDGET", 5 * live.FULL_CALLS)
        assert run(conn, site(BEFORE), store, DAY).counts["sweep_read"] == 5
    result = run(conn, site(), store, DAY + timedelta(minutes=12))
    assert result.counts["feed_gap"] == 1 and result.counts["sweep_probed"] == 5
    assert result.counts["sweep_unchanged"] == 4 and result.counts["sweep_read"] == 9 + 1
    assert_changes(conn, result, HB4135_EVENTS)
    assert cursor(conn)["queue"] == [] and cursor(conn)["full"] == []


def test_a_cursor_saved_before_this_change_goes_on(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert State.load({"queue": ["a", "b"], "queue_full": True}).full == ["a", "b"]
    assert State.load({"queue": ["a", "b"], "queue_full": False}).full == []
    _before_and_build(conn, store)
    with monkeypatch.context() as m:
        m.setattr(live, "SWEEP_BUDGET", 5 * live.FULL_CALLS)
        run(conn, site(BEFORE), store, DAY)
    old = {k: v for k, v in cursor(conn).items() if k != "full"}
    save_cursor(conn, SOURCE, MI, Cursor({**old, "queue_full": True}))
    conn.commit()
    result = run(conn, site(BEFORE), store, DAY + WAIT)
    assert_idempotent(conn, result)
    assert result.counts["feed_gap"] == 0 and result.counts["sweep_bills"] == 0
    assert result.counts["sweep_read"] == 9 and result.counts["sweep_probed"] == 0


@pytest.mark.parametrize("saves", [0, 1])
def test_a_run_killed_between_commit_and_save_loses_no_queued_bill(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch, saves: int
) -> None:
    """Killed at the first or second save of a sweep in batches of 6. The bills whose save went
    through are done; the next starts read every other one in full."""

    class Killed(BaseException):
        pass

    _before_and_build(conn, store)
    real, left = live._Run.save, [saves]

    def save(self: Any) -> None:
        if left[0] == 0:
            raise Killed
        left[0] -= 1
        real(self)

    with monkeypatch.context() as m:
        m.setattr(live._Run, "save", save)
        with pytest.raises(Killed):
            run(conn, site(BEFORE), store, DAY)
    conn.rollback()
    if saves:
        assert len(cursor(conn)["queue"]) == 14 - live.SWEEP_CHUNK
    read, now = 0, DAY + WAIT
    for _ in range(3):
        result = run(conn, site(BEFORE), store, now)
        assert_idempotent(conn, result)
        read += result.counts["sweep_read"]
        now += WAIT
    assert read == 14 - live.SWEEP_CHUNK * saves
    assert cursor(conn)["queue"] == [] and cursor(conn)["full"] == []


def test_many_recent_bills_are_swept_within_hours() -> None:
    """The arithmetic of decision 0974: 400 recent bills, read in full at 1.25 and 10 seconds a
    request, are done in under 3 and under 8 hours."""
    runs = -(-400 // (live.SWEEP_BUDGET // live.FULL_CALLS))
    for each, hours in ((1.25, 3), (10.0, 8)):
        run_takes = timedelta(seconds=(1 + 2 + live.SWEEP_BUDGET) * each)
        assert runs * (run_takes + WAIT) < timedelta(hours=hours)


def test_the_last_day_of_a_legislature() -> None:
    assert live.last_day(date(2026, 12, 31)) and live.last_day(date(2028, 12, 31))
    for other in (date(2026, 12, 30), date(2027, 1, 1), date(2025, 12, 31), date(2027, 12, 31)):
        assert not live.last_day(other)


def one_version_less(bill: str) -> dict[str, bytes]:
    """The bill's documents without the newest: a change its history does not show."""
    documents = ET.fromstring(unwrap(read(f"{bill}-documents.xml.gz")))
    rows = sorted(documents, key=lambda r: int(r.findtext("BillVersionValue") or 0))
    documents.remove(rows[-1])
    return {"documents": wrapped(ET.tostring(documents, encoding="unicode"))}


def december(conn: Any, store: LocalRawStore, day: int, before: Any) -> None:
    """The backfill and the feed build of 14 bills, on this day of December 2026."""
    in_session(conn)
    at = datetime(2026, 12, day, 20, 0, tzinfo=UTC)
    run(conn, routes(FEED_BILLS, override=before), store, at)
    run(conn, site(before), store, at + WAIT)


LAST_MINUTES = datetime(2027, 1, 1, 4, 58, tzinfo=UTC)  # December 31, 11:58 PM in Detroit


@pytest.mark.parametrize(("early", "read_full"), [(0, 14), (1, 12)])
def test_a_sweep_just_before_a_new_legislature_leaves_nothing(
    conn: Any, store: LocalRawStore, early: int, read_full: int
) -> None:
    """An outage ends at 11:58 PM on December 31 with 14 bills to read in full, and the last one
    has a new version. The next start clears the queue, so this run must read them all. A day
    earlier it stops at the usual 12."""
    last = "2026-SB-1234"
    december(conn, store, 29, {last: one_version_less(last)})
    result = run(conn, site(), store, LAST_MINUTES - timedelta(days=early))
    assert result.counts["feed_gap"] == 1 and result.counts["sweep_probed"] == 0
    assert result.counts["sweep_read"] == read_full
    assert len(cursor(conn)["queue"]) == 14 - read_full
    found = [("SB 1234", "version.added")] if early == 0 else []
    assert run_events(conn, result.run_id) == found
    if early == 0:
        new = site()
        for chamber in ("House", "Senate"):
            new.routes[listing_url("2027-2028", chamber)] = listing(chamber, set())
        assert_idempotent(conn, run(conn, new, store, LAST_MINUTES + WAIT * 5))
        assert cursor(conn)["biennium"] == "2027-2028" and cursor(conn)["queue"] == []


def test_a_gap_on_the_last_day_reads_in_full_while_full_reads_wait(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """HB 4135 is read in full early in the last sweep and then gets a version its history does
    not show. No later day reads it, so a gap while the sweep waits reads it in full again, as
    every gap did before K-1198."""
    history = {"history": BEFORE["2025-HB-4135"]["history"]}
    december(conn, store, 30, BEFORE)
    with monkeypatch.context() as m:
        for name in ("SWEEP_BUDGET", "LAST_DAY_BUDGET"):
            m.setattr(live, name, 5 * live.FULL_CALLS, raising=False)
        first = run(conn, site(BEFORE), store, LAST_MINUTES - timedelta(minutes=12))
        assert first.counts["sweep_read"] == 5
    result = run(conn, site({"2025-HB-4135": history}), store, LAST_MINUTES)
    assert result.counts["feed_gap"] == 1 and result.counts["sweep_read"] == 14
    assert ("HB 4135", "version.added") in run_events(conn, result.run_id)
    assert cursor(conn)["queue"] == [] and cursor(conn)["full"] == []
