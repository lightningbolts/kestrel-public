"""K-134 Louisiana fast adapter against a scratch database (decision 0149, section 1).

The site keeps no history, so the tests replay May 2026 from the pages recorded in November:
each page is cut back to the evening of a day (`la_fixtures.page_as_of`), and the daily PDFs
recorded for May 11 and 12 are posted or not by the hour. No test calls the live source
(rule 14).

Checked here: a first run is a silent backfill; a daily PDF brings the bills it names to the
front of the queue and a live run records exactly the day's events; a PDF posted late changes
nothing; the same pages twice write nothing; settled bills leave the rotation and come back when
a daily PDF names them; out of session the runner reads once a day; and a full turn of the
rotation fits in the hour of the freshness target.
"""

from __future__ import annotations

import math
from datetime import UTC, date, datetime
from typing import Any

from kestrel_ingest.adapters.la_legis import endpoints
from kestrel_ingest.adapters.la_legis.live import RUN_REQUESTS, run_live
from kestrel_ingest.adapters.la_legis.parse import LA, SOURCE, bill_numbers
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.fast.registry import FAST_ADAPTERS
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

from fast import la_fixtures as fx
from fast.kit import (
    Recorded,
    ReplayHttp,
    assert_changes,
    assert_idempotent,
    assert_silent_backfill,
    count,
)

# Times in UTC; Louisiana is on Central Daylight Time (UTC-5) in May.
MAY11_MORNING = datetime(2026, 5, 11, 14, 0, tzinfo=UTC)  # 9 AM: before the day's PDFs
MAY12_AFTERNOON = datetime(2026, 5, 12, 20, 0, tzinfo=UTC)  # 3 PM: May 11's PDFs are up
MAY12_EVENING = datetime(2026, 5, 13, 0, 0, tzinfo=UTC)  # 7 PM: the House's May 12 PDF is up
MAY12_NIGHT = datetime(2026, 5, 13, 3, 0, tzinfo=UTC)  # 10 PM: the Senate's too
MAY13_EVENING = datetime(2026, 5, 14, 0, 0, tzinfo=UTC)  # 7 PM on May 13


def seed(conn: Any) -> None:
    ensure_state(conn, "la")
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2026', '2026 Regular Session', 'regular', true,"
        " '2026-03-09', '2026-06-01')",
        (LA,),
    )
    conn.commit()


def run(conn: Any, store: LocalRawStore, client: ReplayHttp, now: datetime) -> RunResult:
    result = run_live(conn, client, store, now=now)
    assert result is not None, "the run was due"
    assert result.status == "succeeded" and result.errors == [], result.errors
    return result


def backfilled(conn: Any, store: LocalRawStore) -> RunResult:
    seed(conn)
    result = run_live(conn, ReplayHttp(fx.routes(date(2026, 5, 10))), store, now=MAY11_MORNING)
    assert_silent_backfill(conn, result)
    assert result is not None
    return result


def raw_rows(conn: Any) -> int:
    return count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE)


def test_a_first_run_is_a_silent_backfill(conn: Any, store: LocalRawStore) -> None:
    result = backfilled(conn, store)
    assert result.counts["changed"] == len(fx.BILLS)
    assert count(conn, "select count(*) from core.bills where jurisdiction_id = %s", LA) == 9
    assert count(conn, "select count(*) from core.bill_events") == 0
    # Raw first (rule 3): the bill list, and every bill page.
    assert raw_rows(conn) >= 1 + len(fx.BILLS)
    state = load_cursor(conn, SOURCE, LA).value
    assert state["backfill"] is None and sorted(state["seen"]) == sorted(
        f"2026/{b}" for b in fx.BILLS
    )


def page_urls(client: ReplayHttp) -> list[str]:
    return [u.rsplit("b=", 1)[1].split("&")[0] for u in client.urls if "BillInfo.aspx" in u]


def test_live_runs_follow_the_daily_pdfs(conn: Any, store: LocalRawStore) -> None:
    """Change detection: each day's pages write exactly that day's history rows (read by hand
    against the recorded pages), and the bills a daily PDF names are read first."""
    backfilled(conn, store)

    # May 12, 3 PM: May 11's PDFs are posted and the pages show May 11.
    client = ReplayHttp(fx.routes(date(2026, 5, 11), posted=("h0511", "s0511")))
    result = run(conn, store, client, MAY12_AFTERNOON)
    assert_changes(
        conn,
        result,
        [
            ("HB 4", "action.added"),  # Reported with amendments (10-8).
            ("SB 1", "action.added"),  # Received from the House without amendments.
            ("SB 2", "action.added"),
        ],
    )
    assert result.counts["daily_bills"] > 0

    # 7 PM: the House's May 12 PDF is up; the Senate's is not yet (a 404).
    client = ReplayHttp(fx.routes(date(2026, 5, 12), posted=("h0511", "s0511", "h0512")))
    result = run(conn, store, client, MAY12_EVENING)
    assert_changes(
        conn,
        result,
        [
            ("HB 4", "action.added"),  # passed to 3rd reading
            ("HB 4", "action.added"),  # scheduled for floor debate on 05/13
            ("SB 1", "action.added"),  # enrolled, signed by the President
            ("SB 1", "action.added"),  # signed by the Speaker
            ("SB 2", "action.added"),
            ("SB 2", "action.added"),
        ],
    )
    # The House PDF names HB 4 first, so its page is the first one read.
    assert page_urls(client)[0] == "HB4"

    # 10 PM: the Senate's PDF is posted late. It is stored; the other three answer 304, and
    # the pages are as they were, so nothing is stored or written again.
    before = raw_rows(conn)
    client = ReplayHttp(fx.routes(date(2026, 5, 12), posted=("h0511", "s0511", "h0512", "s0512")))
    result = run(conn, store, client, MAY12_NIGHT)
    assert_idempotent(conn, result)
    assert raw_rows(conn) == before + 1  # the Senate PDF only
    # HCR 1 (withdrawn) and SR 1 (adopted) have settled and left the rotation.
    state = load_cursor(conn, SOURCE, LA).value
    assert state["settled"] == ["2026/HCR1", "2026/SR1"]
    assert sorted(page_urls(client)) == sorted(set(fx.BILLS) - {"HCR1", "SR1"})
    assert result.counts["same_page"] == 7

    # May 13, 7 PM: HB 4 passes the House on a roll call; SB 1 and SB 2 go to the Governor.
    client = ReplayHttp(fx.routes(date(2026, 5, 13), posted=("h0512", "s0512")))
    result = run(conn, store, client, MAY13_EVENING)
    assert_changes(
        conn,
        result,
        [
            ("HB 4", "action.added"),  # Read third time ... Finally passed
            ("HB 4", "stage.changed"),
            ("HB 4", "vote.recorded"),  # 64-32 (vote 1472453)
            ("SB 1", "action.added"),  # Sent to the Governor
            ("SB 1", "stage.changed"),
            ("SB 2", "action.added"),
            ("SB 2", "stage.changed"),
        ],
    )
    vote = endpoints.document("1472453")
    assert vote in client.urls  # the changed page's floor vote PDF


def test_the_same_pages_twice_write_nothing(conn: Any, store: LocalRawStore) -> None:
    """Idempotency: with the page digests forgotten, every page is parsed and committed again,
    and the committer finds nothing new."""
    backfilled(conn, store)
    routes = fx.routes(date(2026, 5, 12), posted=("h0512",))
    run(conn, store, ReplayHttp(routes), MAY12_EVENING)
    state = load_cursor(conn, SOURCE, LA).value
    save_cursor(conn, SOURCE, LA, Cursor({**state, "seen": {}, "settled": [], "pdfs": {}}))
    result = run(conn, store, ReplayHttp(routes), MAY12_NIGHT)
    assert_idempotent(conn, result)
    assert result.counts["unchanged"] == len(fx.BILLS) and result.counts["changed"] == 0


def test_a_daily_pdf_brings_a_settled_bill_back(conn: Any, store: LocalRawStore) -> None:
    """A settled bill leaves the rotation, but a daily PDF that names it reads it again (a veto
    override, a correction)."""
    backfilled(conn, store)
    state = load_cursor(conn, SOURCE, LA).value
    save_cursor(conn, SOURCE, LA, Cursor({**state, "settled": ["2026/SB1"]}))
    client = ReplayHttp(fx.routes(date(2026, 5, 11), posted=("s0511",)))
    run(conn, store, client, MAY12_AFTERNOON)
    assert "SB1" in page_urls(client)  # s0511 names SB 1
    assert "2026/SB1" not in load_cursor(conn, SOURCE, LA).value["settled"]
    # Without a PDF that names it, a settled bill is not read.
    state = load_cursor(conn, SOURCE, LA).value
    save_cursor(conn, SOURCE, LA, Cursor({**state, "settled": ["2026/SB1"]}))
    client = ReplayHttp(fx.routes(date(2026, 5, 11), posted=("s0511",)))
    run(conn, store, client, MAY12_EVENING)  # s0511 answers 304 now
    assert "SB1" not in page_urls(client)


def test_a_bill_number_with_no_bill_is_skipped(conn: Any, store: LocalRawStore) -> None:
    backfilled(conn, store)
    routes = fx.routes(date(2026, 5, 11))
    routes[endpoints.bill_info(fx.CODE, "HB9999")] = Recorded(
        fx.body("page-26RS-HB9999.html.gz"), "text/html"
    )
    state = load_cursor(conn, SOURCE, LA).value
    save_cursor(conn, SOURCE, LA, Cursor({**state, "queue": ["2026/HB9999"]}))
    result = run(conn, store, ReplayHttp(routes), MAY12_AFTERNOON)
    # HB 9999 is past the bill list's highest number, so it is dropped from the queue unread.
    assert result.counts["skipped"] == 0 and result.counts["failed"] == 0
    assert "2026/HB9999" not in load_cursor(conn, SOURCE, LA).value["queue"]


def test_out_of_session_it_reads_once_a_day(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    july = datetime(2026, 7, 15, 14, 0, tzinfo=UTC)
    routes = fx.routes(date(2026, 7, 14))
    assert_silent_backfill(conn, run_live(conn, ReplayHttp(routes), store, now=july))
    assert run_live(conn, ReplayHttp(routes), store, now=july.replace(minute=2)) is None
    client = ReplayHttp(routes)
    result = run(conn, store, client, july.replace(day=16))
    # Out of session no daily PDF is asked for; the rotation still reads the bill pages.
    assert not any("lastlegs" in u for u in client.urls)
    assert_idempotent(conn, result)


def test_a_full_turn_fits_the_freshness_target() -> None:
    """At 12 runs an hour, the request budget covers every bill of the 2026 session, with
    room for the bill list, the four daily PDFs and some changed pages' documents."""
    (la,) = [a for a in FAST_ADAPTERS if a.source == SOURCE]
    assert la.target.total_seconds() == 3600 and la.in_session_only
    bills = len(bill_numbers(fx.body("search-26RS.html.gz")))
    runs = la.target.total_seconds() / 300
    overhead = 1 + 4  # the bill list and the four daily PDFs of each run
    assert math.floor(runs) * (RUN_REQUESTS - overhead) >= bills * 1.2  # 20% for documents


# --- K-290: floor vote PDFs are read back from the raw store (decision 0368) ---------------------


def test_k290_a_changed_page_reads_its_floor_votes_back_from_the_raw_store(
    conn: Any, store: LocalRawStore, tmp_path: Any
) -> None:
    """Every page read again and committed (the digests forgotten). Before K-290 each changed
    page fetched and stored its floor vote PDFs again; now a PDF stored before is read back
    from the raw store and neither fetched nor stored. A copy the store cannot give back is
    fetched."""
    backfilled(conn, store)
    routes = fx.routes(date(2026, 5, 13), posted=("h0512", "s0512"))
    run(conn, store, ReplayHttp(routes), MAY13_EVENING)
    state = load_cursor(conn, SOURCE, LA).value
    save_cursor(conn, SOURCE, LA, Cursor({**state, "seen": {}, "settled": [], "pdfs": {}}))
    before = raw_rows(conn)
    client = ReplayHttp(routes)
    result = run(conn, store, client, MAY13_EVENING.replace(hour=1))
    assert_idempotent(conn, result)
    assert result.counts["votes_reused"] == 8
    assert not any(u in client.urls for u in fx.votes())
    assert result.counts["requests"] == 14  # 22 before K-290
    assert raw_rows(conn) - before == 11  # 19 before K-290
    # The same run against a raw store that lost them: the PDFs are fetched again.
    save_cursor(conn, SOURCE, LA, Cursor({**state, "seen": {}, "settled": [], "pdfs": {}}))
    client = ReplayHttp(routes)
    again = run(conn, LocalRawStore(tmp_path / "empty"), client, MAY13_EVENING.replace(hour=2))
    assert_idempotent(conn, again)
    assert "votes_reused" not in again.counts
    assert sum(u in fx.votes() for u in client.urls) == 8
