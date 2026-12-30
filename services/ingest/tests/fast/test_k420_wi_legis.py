"""K-420: Wisconsin between sessions checks its lists at every idle start and sweeps once a
Central day (decision 0478).

The cheap check is the two vote lists, the two calendar lists (and a calendar dated today), and
the committee schedule (the hearings): 5 requests when nothing is on today's calendars, and
nothing stored when no byte changed. The six proposal lists join it every `LISTING_IDLE`. A bill
with a new roll call, on a new or changed calendar or meeting, or whose listed status moved is
read at once. The full sweep, which every idle start ran before, runs on the day's first start
only. Recorded pages through `ReplayHttp` (rule 14).
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import pytest
from kestrel_ingest.adapters.wi_legis import live, parse
from kestrel_ingest.adapters.wi_legis.live import run_live
from kestrel_ingest.adapters.wi_legis.parse import SOURCE, WI
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor

from fast import kit
from fast import wi_fixtures as wi
from fast.kit import ReplayHttp
from fast.test_k129_wi_db import FEB18, FEB19, FEB19_EVENTS

VOTES = [parse.vote_list_url(wi.YEAR, h) for h in ("assembly", "senate")]
CALENDARS = [parse.calendar_list_url(wi.YEAR, h) for h in ("assembly", "senate")]
LISTS = [parse.listing_url(wi.YEAR, h, k) for h, k in parse.LISTS]
CHECK = [*VOTES, *CALENDARS, parse.schedule_url(wi.DAY)]
CHANGED = ("ab493", "ab604", "ab670", "ab759", "ab905", "ar15", "sb439", "sb628", "sb929")


def pages(codes: tuple[str, ...]) -> set[str]:
    return {parse.proposal_url(wi.YEAR, wi.ref(c)) for c in codes}


def written(conn: Any) -> tuple[int, ...]:
    """What a start could write besides its run log: raw objects, events, bill changes."""
    return (
        kit.count(conn, "select count(*) from ingest.raw_objects"),
        kit.count(conn, "select count(*) from core.bill_events"),
        kit.count(conn, "select count(*) from core.bill_actions"),
        kit.count(conn, "select count(*) from core.bills where changed_at > %s", FEB19),
    )


def quiet() -> ReplayHttp:
    """The site the night of February 18, with no floor calendar and no meeting on the 19th."""
    return wi.replay(wi.BEFORE, last_vote=wi.LAST_VOTE_BEFORE, calendars=(), meetings=())


@pytest.fixture
def idle(conn: Any, store: LocalRawStore) -> Any:
    """The backfill the night of February 18; the session then ends that day."""
    run_live(conn, quiet(), store, now=FEB18)
    conn.cursor().execute(
        "update core.sessions set end_date = %s where jurisdiction_id = %s",
        (date(2026, 2, 18), WI),
    )
    conn.commit()
    return conn


def test_the_idle_pace_is_five_minutes() -> None:
    assert idle_every("wi-legis") == fast.IDLE


def test_an_unchanged_idle_start_is_five_requests_and_writes_nothing(
    idle: Any, store: LocalRawStore
) -> None:
    swept = run_live(idle, quiet(), store, now=FEB19)  # the day's first start sweeps
    assert swept is not None and swept.counts["swept"] == 1
    assert swept.counts["bills_rotated"] == 10
    before = written(idle)
    http = quiet()
    check = run_live(idle, http, store, now=FEB19 + timedelta(minutes=5))
    kit.assert_idempotent(idle, check)
    assert check is not None and http.urls == CHECK and check.counts["requests"] == 5
    assert check.counts["swept"] == 0 and check.counts["bills_rotated"] == 0
    assert check.counts["lists_unchanged"] == 5
    assert written(idle) == before
    # Fifteen minutes after the sweep the six proposal lists are due: still nothing stored.
    again = quiet()
    later = run_live(idle, again, store, now=FEB19 + timedelta(minutes=15))
    kit.assert_idempotent(idle, later)
    assert again.urls == [*CHECK, *LISTS]
    assert later is not None and later.counts["bills_listed_changed"] == 0
    assert written(idle) == before


def test_an_idle_start_whose_check_moved_reads_only_what_changed(
    idle: Any, store: LocalRawStore
) -> None:
    run_live(idle, quiet(), store, now=FEB19)  # the day's sweep, nothing new yet
    http = wi.replay(wi.DAY, last_vote=wi.LAST_VOTE)
    after = run_live(idle, http, store, now=FEB19 + timedelta(minutes=5))
    # The check, with the day's new calendar; then the bills it names, the two roll calls'
    # bills and the three committee meetings' bills. The lists are not due; no sweep.
    calendar = parse.calendar_url(wi.YEAR, "assembly", wi.CALENDAR)
    assert http.urls[:6] == [*VOTES, CALENDARS[0], calendar, CALENDARS[1], CHECK[-1]]
    read = {u for u in http.urls if u.startswith(f"{parse.BASE}/{wi.YEAR}/proposals/")}
    assert read == pages(CHANGED)
    assert after is not None and after.counts["swept"] == 0
    assert after.counts["bills_rotated"] == 0
    kit.assert_changes(idle, after, FEB19_EVENTS)


def test_the_next_days_first_start_sweeps_again(idle: Any, store: LocalRawStore) -> None:
    run_live(idle, quiet(), store, now=FEB19)
    assert load_cursor(idle, SOURCE, WI).value["swept_on"] == "2026-02-19"
    feb20 = FEB19 + timedelta(days=1)
    routes = wi.site(wi.DAY, last_vote=wi.LAST_VOTE)
    routes[parse.schedule_url(date(2026, 2, 20))] = routes[parse.schedule_url(wi.DAY)]
    http = ReplayHttp(routes)
    nxt = run_live(idle, http, store, now=feb20)
    assert nxt is not None and nxt.status == "succeeded", nxt and nxt.errors
    assert nxt.counts["swept"] == 1
    assert set(LISTS) <= set(http.urls)
    assert pages(wi.BILLS) <= set(http.urls)  # every listed bill, AR 15 new among them
    assert load_cursor(idle, SOURCE, WI).value["swept_on"] == "2026-02-20"


def test_in_session_every_start_still_reads_the_lists(conn: Any, store: LocalRawStore) -> None:
    run_live(conn, quiet(), store, now=FEB18)
    routes = dict(quiet().routes)
    routes[parse.schedule_url(wi.BEFORE)] = routes[parse.schedule_url(wi.DAY)]
    http = ReplayHttp(routes)
    out = run_live(conn, http, store, now=FEB18 + timedelta(minutes=5))
    assert out is not None and "swept" not in out.counts
    assert set(LISTS) <= set(http.urls)
    assert out.counts["bills_rotated"] >= live.SWEEP_MIN
