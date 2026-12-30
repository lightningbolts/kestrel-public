"""K-419: Colorado between sessions checks its listing at every idle start and sweeps once a
Mountain day (decision 0477).

The cheap check is the bill search sorted by last action, page 1: one request when no last
action moved, and nothing stored (the page's digest without its form tokens is the one last
stored). A changed measure is fetched at once. The 50-bill sweep, once sized for one run a day,
runs on the day's first start only. Recorded pages through `ReplayHttp` (rule 14).
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from kestrel_ingest.adapters.co_leg import live
from kestrel_ingest.adapters.co_leg.parse import CO, SOURCE
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor

from . import kit
from .co_leg_fixtures import MEMORIAL, bill_url
from .kit import ReplayHttp
from .test_k122_co_leg_db import NOW, SEARCH, before_routes, routes

MEMORIALS = ["HM26-1001", "HM26-1002", "SJM26-001", "SJM26-002", "SJM26-003", "SM26-001"]
PAGES = {bill_url(b) for b in MEMORIALS}
DAY = NOW + timedelta(days=1)  # 12:00 Mountain, November 27: out of session


def run(conn: Any, http: ReplayHttp, store: LocalRawStore, at: Any) -> Any:
    """A start with the default sweep size, as cron runs it."""
    return live.run(conn, http, store, at, extra=MEMORIAL)


def written(conn: Any) -> tuple[int, ...]:
    """What a start could write besides its run log: raw objects, events, bill changes."""
    return (
        kit.count(conn, "select count(*) from ingest.raw_objects"),
        kit.count(conn, "select count(*) from core.bill_events"),
        kit.count(conn, "select count(*) from core.bill_actions"),
        kit.count(conn, "select count(*) from core.bills where changed_at > %s", DAY),
    )


@pytest.fixture
def co(conn: Any) -> Any:
    ensure_state(conn, "co")
    conn.commit()
    return conn


def test_the_idle_pace_is_five_minutes() -> None:
    assert idle_every("co-leg") == fast.IDLE


def test_an_unchanged_idle_start_is_one_request_and_writes_nothing(
    co: Any, store: LocalRawStore
) -> None:
    run(co, ReplayHttp(routes()), store, NOW)  # the backfill
    swept = run(co, ReplayHttp(routes()), store, DAY)  # the day's first start sweeps
    assert swept.counts["bills_swept"] == len(MEMORIALS)
    before = written(co)
    http = ReplayHttp(routes())
    check = run(co, http, store, DAY + timedelta(minutes=5))
    kit.assert_idempotent(co, check)
    assert http.urls == [SEARCH] and check.counts["requests"] == 1
    assert check.counts["bills_swept"] == 0 and check.counts["bills"] == 0
    assert written(co) == before
    # Five minutes on, the same one request: no second sweep that day.
    again = ReplayHttp(routes())
    run(co, again, store, DAY + timedelta(minutes=10))
    assert again.urls == [SEARCH]


def test_an_idle_start_whose_listing_moved_fetches_only_what_changed(
    co: Any, store: LocalRawStore
) -> None:
    run(co, ReplayHttp(before_routes()), store, NOW)
    run(co, ReplayHttp(before_routes()), store, DAY)  # the day's sweep, nothing new yet
    http = ReplayHttp(routes())
    after = run(co, http, store, DAY + timedelta(minutes=5))
    # The search, the two changed measures and the one roll call posted since; no sweep.
    assert http.urls == [
        SEARCH,
        bill_url("SJM26-002"),
        bill_url("HM26-1002"),
        "https://leg.colorado.gov/bill_votes/28728",
    ]
    assert after.counts["bills_swept"] == 0
    kit.assert_changes(
        co,
        after,
        [
            ("HM 1002", "action.added"),
            ("HM 1002", "vote.recorded"),
            ("SJM 2", "action.added"),
            ("SJM 2", "stage.changed"),
        ],
    )


def test_the_next_days_first_start_sweeps_again(co: Any, store: LocalRawStore) -> None:
    run(co, ReplayHttp(routes()), store, NOW)
    run(co, ReplayHttp(routes()), store, DAY)
    assert load_cursor(co, SOURCE, CO).value["swept_on"] == "2026-11-27"
    http = ReplayHttp(routes())
    nxt = run(co, http, store, DAY + timedelta(days=1))
    kit.assert_idempotent(co, nxt)
    assert nxt.counts["bills_swept"] == len(MEMORIALS)
    assert PAGES <= set(http.urls)
    assert load_cursor(co, SOURCE, CO).value["swept_on"] == "2026-11-28"


def test_in_session_every_start_still_sweeps(co: Any, store: LocalRawStore) -> None:
    run(co, ReplayHttp(routes()), store, NOW)
    opening = NOW.replace(year=2027, month=1, day=13)  # the 2027 session's first day
    for minutes in (0, 5):
        out = run(co, ReplayHttp(routes()), store, opening + timedelta(minutes=minutes))
        assert out.counts["bills_swept"] == min(live.SWEEP_IN_SESSION, len(MEMORIALS))
