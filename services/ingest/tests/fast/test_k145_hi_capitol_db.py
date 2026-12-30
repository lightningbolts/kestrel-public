"""K-145 Hawaii fast adapter against a scratch database (decision 0149, section 1).

The pages were recorded once from data.capitol.hawaii.gov in November 2026, after the 2026
session (`hi_fixtures`). The tests replay them at the runner's own URLs:

* T0, a backfill: the reports and pages as they stood before the newest status rows of SB 99
  (the Governor signed it as Act 113) and SB 3262 (vetoed) were entered.
* T1, a live run: the recorded reports and pages. Only the two measures whose report line
  changed are read; a fetch of any other page is unrecorded and fails the test.

No test calls the site (rule 14).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.hi_capitol import endpoints
from kestrel_ingest.adapters.hi_capitol.live import RETRY_LIMIT, State, run_live
from kestrel_ingest.adapters.hi_capitol.parse import HI, SOURCE, TZ
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

from fast.hi_fixtures import measure_page, measure_url, page_before, reports
from fast.kit import (
    Recorded,
    ReplayHttp,
    assert_changes,
    assert_idempotent,
    assert_silent_backfill,
    count,
    run_events,
)

HONOLULU = ZoneInfo(TZ)
MEASURES = ["HB472", "HCR4", "HR3", "SB278", "SB3262", "SB99", "SCR20"]
T0 = datetime(2026, 3, 20, 9, 0, tzinfo=HONOLULU)  # in session
T1 = datetime(2026, 3, 20, 9, 5, tzinfo=HONOLULU)
T2 = datetime(2026, 3, 20, 9, 10, tzinfo=HONOLULU)
HTML = "text/html"


def utc(at: datetime) -> datetime:
    return at.astimezone(UTC)


def seed(conn: Any) -> None:
    """Hawaii and its 2026 session, as the Open States backstop stores them (one per year)."""
    ensure_state(conn, "hi")
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2026', '2026 Regular Session', 'regular', true,"
        " '2026-01-21', '2026-05-08')",
        (HI,),
    )
    conn.commit()


def routes(
    pages: dict[str, bytes], earlier: dict[str, Any] | None = None, listed: list[str] = MEASURES
) -> dict[str, Recorded]:
    out = {url: Recorded(body, HTML) for url, body in reports(listed, earlier).items()}
    out.update({measure_url(k): Recorded(body, HTML) for k, body in pages.items()})
    return out


def before() -> tuple[dict[str, bytes], dict[str, Any]]:
    """The pages and report lines at T0: SB 99 without its two Act rows, SB 3262 without its
    two veto rows."""
    sb99, sb99_line = page_before("SB99", 2)
    sb3262, sb3262_line = page_before("SB3262", 2)
    pages = {k: measure_page(k) for k in MEASURES}
    pages.update(SB99=sb99, SB3262=sb3262)
    return pages, {"SB99": sb99_line, "SB3262": sb3262_line}


def backfill(conn: Any, store: LocalRawStore) -> Any:
    seed(conn)
    pages, earlier = before()
    result = run_live(conn, ReplayHttp(routes(pages, earlier)), store, now=utc(T0))
    assert_silent_backfill(conn, result)
    return result


def live_http(keys: list[str]) -> ReplayHttp:
    """The recorded reports, and the recorded pages of exactly `keys`."""
    return ReplayHttp(routes({k: measure_page(k) for k in keys}))


# --- the four required tests -------------------------------------------------------------------


def test_first_run_is_a_silent_backfill(conn: Any, store: LocalRawStore) -> None:
    result = backfill(conn, store)
    assert result.counts["changed"] == len(MEASURES)
    assert result.counts["requests"] == 6 + len(MEASURES)  # six reports, one page each
    # No events, so no deliveries: every delivery comes from one event (rule 5).
    assert count(conn, "select count(*) from core.bill_events") == 0
    assert count(conn, "select count(*) from core.bills where jurisdiction_id = %s", HI) == 7
    # Raw first (rule 3): six report parts and one page per measure, each with its row.
    assert count(
        conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE
    ) == 6 + len(MEASURES)
    state = State.load(load_cursor(conn, SOURCE, HI).value)
    assert state.backfill is None and state.year == 2026
    assert sorted(state.lines) == MEASURES
    cur = conn.cursor()
    cur.execute(
        "select identifier, stage from core.bills where jurisdiction_id = %s order by 1", (HI,)
    )
    stages = dict(cur.fetchall())
    conn.commit()
    assert stages["SB 99"] == "to_executive" and stages["SB 3262"] == "to_executive"
    assert stages["HB 472"] == "enacted"


def test_a_live_run_writes_exactly_the_new_events(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    result = run_live(conn, live_http(["SB3262", "SB99"]), store, now=utc(T1))
    assert_changes(
        conn,
        result,
        [
            ("SB 3262", "action.added"),
            ("SB 3262", "action.added"),
            ("SB 3262", "bill.vetoed"),
            ("SB 3262", "stage.changed"),
            ("SB 99", "action.added"),
            ("SB 99", "action.added"),
            ("SB 99", "bill.enacted"),
            ("SB 99", "stage.changed"),
        ],
    )
    assert result is not None and result.counts["requests"] == 6 + 2
    cur = conn.cursor()
    cur.execute(
        "select identifier, stage from core.bills where jurisdiction_id = %s order by 1", (HI,)
    )
    stages = dict(cur.fetchall())
    conn.commit()
    assert stages["SB 99"] == "enacted" and stages["SB 3262"] == "vetoed"


def test_the_same_payloads_twice_write_nothing(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    run_live(conn, live_http(["SB3262", "SB99"]), store, now=utc(T1))

    # The same reports: no line changed, so no page is read.
    again = run_live(conn, live_http([]), store, now=utc(T2))
    assert_idempotent(conn, again)
    assert again is not None and again.counts["requests"] == 6

    # Every page read again, as if the cursor were lost: the same payloads write no events.
    state = State.load(load_cursor(conn, SOURCE, HI).value)
    state.lines = {}
    save_cursor(conn, SOURCE, HI, state.cursor())
    conn.commit()
    third = run_live(conn, live_http(MEASURES), store, now=utc(T2))
    assert_idempotent(conn, third)
    assert third is not None and third.counts["changed"] == 0
    assert third.counts["unchanged"] == len(MEASURES)


def test_a_backfill_writes_no_deliveries_even_for_new_actions(
    conn: Any, store: LocalRawStore
) -> None:
    """The first run reads the recorded pages, newest rows included: still no events."""
    seed(conn)
    result = run_live(conn, live_http(MEASURES), store, now=utc(T0))
    assert_silent_backfill(conn, result)


# --- the runner's own rules ----------------------------------------------------------------------


def test_committee_votes_are_stored_with_every_member(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    cur = conn.cursor()
    cur.execute(
        "select v.motion_kind, v.reported_counts, v.counts_match,"
        " (select count(*) from core.vote_casts c where c.vote_id = v.id)"
        " from core.votes v join core.bills b on b.id = v.bill_id"
        " where b.identifier = 'HR 3' and b.jurisdiction_id = %s",
        (HI,),
    )
    rows = [list(r) for r in cur.fetchall()]
    conn.commit()
    # PBS: 7 Ayes (one with reservations), 0 Noes, 2 Excused, every member named.
    assert rows == [["committee", {"aye": 7, "nay": 0, "excused": 2}, True, 9]]
    # Every stored roll call adds up, or has no casts to check (vote sums).
    assert count(conn, "select count(*) from core.votes where counts_match is false") == 0


def test_a_failed_page_is_retried_quietly_after_a_backfill(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    pages, earlier = before()
    http = ReplayHttp(routes(pages, earlier))
    http.routes[measure_url("SCR20")] = Recorded(b"", HTML, status=500)
    first = run_live(conn, http, store, now=utc(T0))
    assert first is not None and first.status == "partial"
    assert run_events(conn, first.run_id) == []
    state = State.load(load_cursor(conn, SOURCE, HI).value)
    assert state.quiet == {"SCR20": 1} and "SCR20" not in state.lines

    # The next run reads it again as a backfill: its history is not news.
    second = run_live(
        conn, ReplayHttp(routes({"SCR20": measure_page("SCR20")}, earlier)), store, now=utc(T1)
    )
    assert second is not None and second.status == "succeeded", second and second.errors
    assert run_events(conn, second.run_id) == []
    state = State.load(load_cursor(conn, SOURCE, HI).value)
    assert state.quiet == {} and "SCR20" in state.lines


def test_a_failing_page_is_given_up_after_the_limit(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    http = live_http([])
    http.routes[measure_url("SB99")] = Recorded(b"", HTML, status=503)
    http.routes[measure_url("SB3262")] = Recorded(measure_page("SB3262"), HTML)
    for _ in range(RETRY_LIMIT):
        result = run_live(conn, http, store, now=utc(T1))
        assert result is not None and result.status == "partial"
    assert result.errors[-1] == {"ref": "SB99", "error": f"gave up after {RETRY_LIMIT} runs"}
    state = State.load(load_cursor(conn, SOURCE, HI).value)
    assert "SB99" not in state.retry
    # Given up: the line is taken as read, so the next run does not ask for the page.
    quiet = run_live(conn, live_http([]), store, now=utc(T2))
    assert quiet is not None and quiet.status == "succeeded"


def test_a_carried_over_bill_new_to_kestrel_does_not_alert_its_history(
    conn: Any, store: LocalRawStore
) -> None:
    """SB 99 was introduced in 2025. A live run that meets it first writes it silently."""
    seed(conn)
    others = [k for k in MEASURES if k != "SB99"]
    first = run_live(
        conn,
        ReplayHttp(routes({k: measure_page(k) for k in others}, listed=others)),
        store,
        now=utc(T0),
    )
    assert_silent_backfill(conn, first)
    second = run_live(conn, live_http(["SB99"]), store, now=utc(T1))
    assert_idempotent(conn, second)
    assert second is not None and second.counts["changed"] == 1


def test_a_new_measure_of_this_year_alerts(conn: Any, store: LocalRawStore) -> None:
    """SB 3262 was introduced in 2026: a live run that meets it first announces it."""
    seed(conn)
    others = [k for k in MEASURES if k != "SB3262"]
    run_live(
        conn,
        ReplayHttp(routes({k: measure_page(k) for k in others}, listed=others)),
        store,
        now=utc(T0),
    )
    second = run_live(conn, live_http(["SB3262"]), store, now=utc(T1))
    assert second is not None and second.status == "succeeded", second and second.errors
    events = set(run_events(conn, second.run_id))
    assert {("SB 3262", "bill.introduced"), ("SB 3262", "vote.recorded")} <= events


def test_no_session_row_reads_nothing(conn: Any, store: LocalRawStore) -> None:
    ensure_state(conn, "hi")
    conn.commit()
    http = ReplayHttp({})
    result = run_live(conn, http, store, now=utc(T0))
    assert result is not None and result.status == "partial"
    assert http.urls == []
    assert load_cursor(conn, SOURCE, HI).value == {}


def test_out_of_session_a_run_is_due_at_its_idle_pace(conn: Any, store: LocalRawStore) -> None:
    backfill(conn, store)
    autumn = datetime(2026, 11, 26, 9, 0, tzinfo=HONOLULU)
    state = State.load(load_cursor(conn, SOURCE, HI).value)
    state.checked_at = utc(autumn).isoformat()
    save_cursor(conn, SOURCE, HI, Cursor(state.cursor().value))
    conn.commit()
    later = datetime(2026, 11, 26, 9, 2, tzinfo=HONOLULU)
    assert run_live(conn, ReplayHttp({}), store, now=utc(later)) is None
    assert endpoints.HOST.startswith("https://data.capitol.hawaii.gov")
