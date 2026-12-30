"""K-419: between sessions Maine checks its three change lists at every idle start and sweeps the
legislature once an Eastern day (decision 0477).

The fixtures and the replay are K-139's (`test_k139_me_db`, rule 14). The live day, 2026-04-30,
is after sine die, so Maine is between sessions.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from kestrel_ingest.adapters.me_legislature import endpoints
from kestrel_ingest.adapters.me_legislature.live import GOVERNOR_WINDOW, run_live
from kestrel_ingest.adapters.me_legislature.parse import ME, SOURCE
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

from fast.kit import Recorded, ReplayHttp, count
from fast.test_k139_me_db import EASTERN, LIVE, LIVE_AT, backfill, body, replay

SWEEP_URL = endpoints.session_items(16, 0)


def quiet(day_offset: int = 0) -> ReplayHttp:
    """No new stamp or roll call, the governor's list as recorded on April 30."""
    http = replay("stamps-quiet", "rollcalls-quiet", "sessions", "members")
    http.routes[SWEEP_URL] = Recorded(body("items-live"))
    day = (LIVE_AT + timedelta(days=day_offset)).astimezone(EASTERN).date()
    http.routes[endpoints.governor_since(day - GOVERNOR_WINDOW)] = Recorded(body("governor-live"))
    return http


def rows(conn: Any, run_id: int) -> tuple[int, int]:
    raw = count(conn, "select count(*) from ingest.raw_objects where run_id = %s", run_id)
    events = count(conn, "select count(*) from core.bill_events where run_id = %s", run_id)
    return raw, events


def test_the_idle_pace_is_five_minutes() -> None:
    assert idle_every("me-legislature") == fast.IDLE


def test_an_idle_start_with_no_change_reads_the_three_lists_only(
    conn: Any, store: LocalRawStore
) -> None:
    backfill(conn, store)
    first = run_live(conn, replay(*LIVE), store, now=LIVE_AT)  # the day's sweep
    assert first is not None and first.counts["swept"] > 0
    bills = count(conn, "select count(*) from core.bills where jurisdiction_id = %s", ME)
    http = quiet()
    check = run_live(conn, http, store, now=LIVE_AT + timedelta(minutes=5))
    assert check is not None and check.status == "succeeded", check and check.errors
    assert check.counts["requests"] == 3
    assert SWEEP_URL not in http.urls
    assert endpoints.sessions() not in http.urls  # the reference comes from the raw store
    assert check.counts["sweep_not_due"] == 1 and check.counts["changed"] == 0
    # The quiet stamp and roll call lists are new bodies once; after that nothing is stored.
    again = run_live(conn, quiet(), store, now=LIVE_AT + timedelta(minutes=10))
    assert again is not None and again.counts["requests"] == 3
    assert rows(conn, again.run_id) == (0, 0)
    assert count(conn, "select count(*) from core.bills where jurisdiction_id = %s", ME) == bills


def test_an_idle_start_whose_lists_changed_reads_those_bills_only(
    conn: Any, store: LocalRawStore
) -> None:
    backfill(conn, store)
    start = load_cursor(conn, SOURCE, ME).value
    run_live(conn, replay(*LIVE), store, now=LIVE_AT)
    # The change lists go back to where the backfill left them, so the day's stamps, roll calls
    # and governor's action are new again; the sweep already ran today.
    swept = load_cursor(conn, SOURCE, ME).value
    assert swept["swept_on"] == "2026-04-30"
    save_cursor(
        conn,
        SOURCE,
        ME,
        Cursor({**swept, **{k: start[k] for k in ("stamp_id", "rollcall_id", "governor")}}),
    )
    http = replay(*LIVE)
    changed = run_live(conn, http, store, now=LIVE_AT + timedelta(minutes=5))
    assert changed is not None and changed.status == "succeeded", changed and changed.errors
    # Three change lists and the one batch of the bills they name; no sweep page.
    assert changed.counts["requests"] == 4
    assert changed.counts["items_changed"] > 0
    assert SWEEP_URL not in http.urls


def test_the_next_days_first_idle_start_sweeps(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    run_live(conn, replay(*LIVE), store, now=LIVE_AT)
    run_live(conn, quiet(), store, now=LIVE_AT + timedelta(minutes=5))
    http = quiet(day_offset=1)
    next_day = run_live(conn, http, store, now=LIVE_AT + timedelta(days=1))
    assert next_day is not None and next_day.status == "succeeded", next_day and next_day.errors
    # The lists, the day's reference reads, and the sweep's one page.
    assert next_day.counts["requests"] == 6
    assert SWEEP_URL in http.urls and next_day.counts["swept"] > 0
    assert load_cursor(conn, SOURCE, ME).value["swept_on"] == "2026-05-01"
