"""K-511 Michigan committee meetings reach core.hearings (decision 0561).

Every page comes from tests/fixtures/mi_legislature_hearings, recorded once from
legislature.mi.gov on 2026-12-05; no test calls the site (rule 14). The recorded calendar is
trimmed here to the meetings a case needs, as a before-and-after pair.

Checked here: a meeting page parses into its chamber, committee, Eastern start time, status and
agenda bills; a live run writes the meetings and tells each stored agenda bill once; the same
pages twice write nothing and record no event; the backfill writes no event and no delivery and
resumes through its cursor; a meeting dropped from the calendar is marked cancelled, and a past
one is left alone.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pg8000.dbapi
import pytest
from fast.kit import Recorded, ReplayHttp, assert_idempotent, count, run_events
from kestrel_ingest.adapters.mi_legislature import hearings as H
from kestrel_ingest.adapters.mi_legislature import hearings_backfill as B
from kestrel_ingest.adapters.mi_legislature.live import ensure_mi
from kestrel_ingest.adapters.mi_legislature.parse import MI
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import (
    Cursor,
    finish_run,
    save_cursor,
    start_run,
)
from wa_wslws.conftest import HOST
from wa_wslws.conftest import conn as _conn
from wa_wslws.conftest import scratch_db as _scratch_db
from wa_wslws.conftest import store as _store

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "mi_legislature_hearings"
EASTERN = ZoneInfo("America/Detroit")
NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)  # 7:00 AM in Lansing

_FIXTURES = (_conn, _scratch_db, _store)


@pytest.fixture()
def conn(request: pytest.FixtureRequest) -> Any:
    return request.getfixturevalue("_conn")


@pytest.fixture()
def store(request: pytest.FixtureRequest) -> LocalRawStore:
    return request.getfixturevalue("_store")


@pytest.fixture()
def scratch_db(request: pytest.FixtureRequest) -> str:
    return request.getfixturevalue("_scratch_db")


def body(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def calendar_only(*ids: int) -> bytes:
    """The recorded calendar cut down to these meetings, as a source that dropped the rest."""
    text = body("calendar.html").decode()
    blocks = re.findall(
        r'<div>\s*<a href="/Committees/AddMeetingToCalendar\?meetingID=\d+".*?</div>', text, re.S
    )
    kept = [b for b in blocks if any(f"meetingID={i}" in b for i in ids)]
    return (
        "<html><head><title>Committee Meetings - Michigan Legislature</title></head><body>"
        + "".join(kept)
        + "</body></html>"
    ).encode()


def routes(ids: tuple[int, ...] = (6213, 6220)) -> dict[str, Recorded]:
    out = {
        H.CALENDAR_URL: Recorded(calendar_only(*ids), "text/html"),
        H.FEED_URL: Recorded(body("comschedule.xml"), "text/xml"),
    }
    for i in ids:
        out[H.MEETING_URL.format(id=i)] = Recorded(body(f"meeting-{i}.html"), "text/html")
    return out


def run(
    conn: Any,
    store: LocalRawStore,
    recorded: dict[str, Recorded],
    now: datetime,
    *,
    live: bool = True,
    force: bool = False,
) -> RunResult:
    kind = "live" if live else "backfill"
    run_id = start_run(conn, f"{H.SOURCE}-hearings", MI, kind)
    ctx = RunContext(conn, ReplayHttp(recorded), store, run_id, kind, now, now.date(), True)
    H.step(ctx, live=live, force=force)
    status = "partial" if ctx.errors else "succeeded"
    finish_run(conn, run_id, status, dict(ctx.counts), ctx.errors)
    return RunResult(run_id, status, ctx.counts, ctx.errors)


def seed(conn: Any) -> None:
    ensure_mi(conn, "2025-2026")
    cur = conn.cursor()
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = '2025-2026'",
        (MI,),
    )
    session_id = cur.fetchone()[0]
    bills = ["SB 839", "HB 6311", "HB 6312", "HB 6313", "HB 6314", "HB 6315", "HB 6316",
             "HB 6420", "SB 178", "SB 177", "SB 25"]  # fmt: skip
    for identifier in bills:
        btype, number = identifier.split()
        cur.execute(
            "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
            " base_number, identifier, title, stage, content_hash, changed_at)"
            " values (%s, %s, %s, %s, %s, %s, %s, 'in_committee', '\\x00', now())",
            (MI, session_id, "mi-lower" if btype == "HB" else "mi-upper", btype, int(number),
             identifier, f"Title of {identifier}"),
        )  # fmt: skip
    # The committee comes from the rosters in production; the meeting links to it by name.
    for chamber in ("mi-lower", "mi-upper"):
        conn.cursor().execute(
            "insert into core.committees (jurisdiction_id, chamber_id, name, source_key)"
            " values (%s, %s, %s, %s)",
            (MI, chamber, "Government Operations", f"test-roster/{chamber}"),
        )
    conn.commit()


def hearing(conn: Any, key: str) -> tuple[Any, ...]:
    cur = conn.cursor()
    cur.execute(
        "select h.status, h.starts_at, h.chamber_id, c.name, h.committee_id is not null,"
        " array(select b.identifier from core.hearing_items i join core.bills b on b.id = i.bill_id"
        "  where i.hearing_id = h.id order by b.identifier)"
        " from core.hearings h left join core.committees c on c.id = h.committee_id"
        " where h.source_key = %s",
        (key,),
    )
    row = cur.fetchone()
    conn.commit()
    return tuple(row)


def deliveries(database: str) -> int:
    """The normalizer role cannot read app.deliveries, so ask the local superuser."""
    c = pg8000.dbapi.connect(host=HOST, database=database, user="kestrel", password="kestrel")
    try:
        cur = c.cursor()
        cur.execute(
            "select case when to_regclass('app.deliveries') is null then 0 else (xpath('/row/c/text()', query_to_xml('select count(*) as c from app.deliveries', false, true, '')))[1]::text::int end"  # noqa: E501
        )
        return int(cur.fetchone()[0])
    finally:
        c.close()


def clear_hearings(conn: Any) -> None:
    conn.cursor().execute("delete from core.hearing_items")
    conn.cursor().execute("delete from core.hearings")
    conn.commit()


# --- parser --------------------------------------------------------------------------------------


def test_a_meeting_parses_with_its_committee_status_and_bills() -> None:
    meeting = H.parse_meeting(body("meeting-6219.html"), 6219)
    assert meeting.chamber_id == "mi-lower"
    assert meeting.committee_name == "Economic Competitiveness"
    assert meeting.committee_code == "hecon"
    assert meeting.status == "cancelled"
    assert meeting.starts_at.astimezone(EASTERN).strftime("%Y-%m-%d %H:%M") == ("2026-12-03 10:30")
    assert meeting.location == "Room 521, House Office Building"
    assert [i.bill.identifier for i in meeting.items] == [
        "HB 6311",
        "HB 6312",
        "HB 6313",
        "HB 6314",
        "HB 6315",
        "HB 6316",
        "HB 6420",
    ]
    past = H.parse_meeting(body("meeting-5000.html"), 5000)
    assert past.chamber_id == "mi-upper"
    assert past.starts_at.astimezone(EASTERN).strftime("%Y-%m-%d %H:%M") == "2025-04-22 13:30"
    assert [i.bill.identifier for i in past.items] == ["SB 178", "SB 177"]


def test_the_calendar_and_feed_name_the_meetings_to_read() -> None:
    found = H.parse_calendar(body("calendar.html"))
    assert 6219 in found and 6213 in found
    feed = H.parse_feed(body("comschedule.xml"))
    assert "Canceled" in feed[6219]


# --- live ----------------------------------------------------------------------------------------


def test_a_live_run_writes_the_hearings_and_tells_their_bills(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    result = run(conn, store, routes((6213, 6220)), NOW)
    assert result.status == "succeeded", result.errors
    _status, starts, chamber, committee, linked, bills = hearing(
        conn, "mi-legislature:meeting:6213"
    )
    assert _status == "scheduled" and chamber == "mi-lower" and linked is True
    assert committee == "Government Operations"
    assert starts.astimezone(EASTERN).strftime("%Y-%m-%d %H:%M") == "2026-12-03 09:00"
    assert bills == ["SB 839"]
    assert run_events(conn, result.run_id) == [("SB 839", "hearing.scheduled")]


def test_a_committee_no_roster_row_fits_is_kept_once_and_linked(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    conn.cursor().execute("delete from core.committees where source_key like 'test-roster/%'")
    conn.commit()
    run(conn, store, routes((6213, 6220)), NOW)
    prefix = "mi-legislature/committee/"
    keyed = f"select count(*) from core.committees where source_key like '{prefix}%'"
    made = count(conn, keyed)
    assert made >= 1
    assert count(conn, "select count(*) from core.hearings where committee_id is null") == 0
    *_, committee, linked, _bills = hearing(conn, "mi-legislature:meeting:6213")
    assert committee == "Government Operations" and linked is True
    run(conn, store, routes((6213, 6220)), NOW + timedelta(minutes=5), force=True)
    assert count(conn, keyed) == made  # a second read adds no committee


def test_the_same_pages_again_write_nothing(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    run(conn, store, routes((6213, 6220)), NOW)
    before = count(conn, "select count(*) from core.hearings")
    again = run(conn, store, routes((6213, 6220)), NOW + timedelta(minutes=5), force=True)
    assert_idempotent(conn, again)
    assert count(conn, "select count(*) from core.hearings") == before


def test_a_meeting_dropped_from_the_calendar_is_cancelled_and_a_past_one_is_left(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    run(conn, store, routes((6213, 6220)), NOW)
    # 6220 leaves the calendar while still ahead.
    result = run(conn, store, routes((6213,)), NOW + timedelta(minutes=5))
    assert result.status == "succeeded", result.errors
    assert hearing(conn, "mi-legislature:meeting:6220")[0] == "cancelled"
    # A past meeting keeps its status even though this calendar never lists it.
    past_routes = routes((6213,))
    past_routes[H.MEETING_URL.format(id=5000)] = Recorded(body("meeting-5000.html"), "text/html")
    run_id = start_run(conn, f"{H.SOURCE}-hearings", MI, "backfill")
    ctx = RunContext(conn, ReplayHttp(past_routes), store, run_id, "backfill", NOW,
                     NOW.date(), True)  # fmt: skip
    assert H.Work(ctx, live=False).read(5000)
    finish_run(conn, run_id, "succeeded", dict(ctx.counts), ctx.errors)
    assert hearing(conn, "mi-legislature:meeting:5000")[0] == "scheduled"
    result = run(conn, store, routes((6213,)), NOW + timedelta(minutes=10))
    assert hearing(conn, "mi-legislature:meeting:5000")[0] == "scheduled"


# --- backfill ------------------------------------------------------------------------------------


def test_the_backfill_is_resumable_and_silent(
    conn: Any, store: LocalRawStore, scratch_db: str
) -> None:
    seed(conn)
    clear_hearings(conn)
    save_cursor(
        conn, "mi-legislature:hearings-backfill", MI, Cursor({"next_id": 6219, "max_id": 6220})
    )
    first = B.run(
        conn,
        ReplayHttp(routes((6219, 6220))),
        store,
        now=NOW,
        limit=1,
        last=6220,
    )
    assert first.status == "succeeded", first.errors
    assert first.counts["changed"] >= 1
    assert count(conn, "select count(*) from core.hearings") == 1
    rest = B.run(conn, ReplayHttp(routes((6219, 6220))), store, now=NOW, last=6220)
    assert count(conn, "select count(*) from core.hearings") == 2
    assert run_events(conn, first.run_id) == []
    assert run_events(conn, rest.run_id) == []
    assert deliveries(scratch_db) == 0
    before = count(conn, "select count(*) from core.hearings")
    again = B.run(conn, ReplayHttp(routes((6219, 6220))), store, now=NOW, last=6220)
    assert_idempotent(conn, again)
    assert count(conn, "select count(*) from core.hearings") == before
