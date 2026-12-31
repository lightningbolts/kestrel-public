"""K-515 Nebraska committee hearings reach core.hearings (decision 0565).

Every payload comes from tests/fixtures/ne_legislature_hearings, recorded once from
nebraskalegislature.gov/calendar/hearings_range.php on 2026-12-05; no test calls the site
(rule 14). The February 10 to 12 fixture is the real schedule for those three session days; the
February 13 fixture is the next window.

Checked here: a window parses into its date, Central start time, committee, room and agenda
bills; a live run writes the hearings and tells each stored ahead bill once; the same window
twice writes nothing and records no event; the backfill writes no event and no delivery and
resumes through its cursor; a hearing dropped from the upcoming window is marked cancelled, and
a past one is left alone.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pg8000.dbapi
import pytest
from fast.kit import Recorded, ReplayHttp, assert_idempotent, count
from kestrel_ingest.adapters.ne_legislature import hearings as H
from kestrel_ingest.adapters.ne_legislature import hearings_backfill as B
from kestrel_ingest.adapters.ne_legislature.live import ensure_ne
from kestrel_ingest.adapters.ne_legislature.parse import NE, SOURCE
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import finish_run, load_cursor, start_run
from wa_wslws.conftest import HOST
from wa_wslws.conftest import conn as _conn
from wa_wslws.conftest import scratch_db as _scratch_db
from wa_wslws.conftest import store as _store

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "ne_legislature_hearings"
CENTRAL = ZoneInfo("America/Chicago")
NOW = datetime(2025, 2, 10, 12, 0, tzinfo=UTC)  # 6:00 AM on February 10 in Lincoln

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


def routes(
    now: datetime, *, first: bytes | None = None, days: int = H.LIVE_DAYS
) -> dict[str, Recorded]:
    start = now.astimezone(CENTRAL).date()
    return {
        H.range_url(start, start + timedelta(days=days)): Recorded(
            first or body("hearings-2025-02-10.html"), "text/html"
        )
    }


def run(
    conn: Any,
    store: LocalRawStore,
    recorded: dict[str, Recorded],
    now: datetime,
    *,
    live: bool = True,
    days: int = H.LIVE_DAYS,
) -> RunResult:
    kind = "live" if live else "backfill"
    run_id = start_run(conn, f"{SOURCE}-hearings", NE, kind)
    ctx = RunContext(
        conn, ReplayHttp(recorded), store, run_id, kind, now, now.astimezone(CENTRAL).date(), True
    )
    H.step(ctx, live=live, days=days)
    status = "partial" if ctx.errors else "succeeded"
    finish_run(conn, run_id, status, dict(ctx.counts), ctx.errors)
    return RunResult(run_id, status, ctx.counts, ctx.errors)


def without(name: str, key: str) -> bytes:
    text = body(name).decode()
    for found in H._CARD.finditer(text):
        meeting = H._meeting(date(2025, 2, 10), found[1])
        if meeting is not None and meeting.key == key:
            return (text[: found.start()] + text[found.end() :]).encode()
    raise AssertionError(f"no meeting {key} in {name}")


def seed(conn: Any) -> None:
    ensure_ne(conn, 109)
    cur = conn.cursor()
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = '109'",
        (NE,),
    )
    session_id = cur.fetchone()[0]
    for number in (77, 467, 457, 109, 217, 366):
        cur.execute(
            "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
            " base_number, identifier, title, stage, content_hash, changed_at)"
            " values (%s, %s, %s, 'LB', %s, %s, %s, 'in_committee', '\\x00', now())",
            (NE, session_id, "ne-legislature", number, f"LB {number}", f"Title of LB {number}"),
        )  # fmt: skip
    # The committee comes from the rosters in production; the meeting links to it by name.
    for name in ("Banking, Commerce and Insurance", "Health and Human Services", "Executive Board"):
        cur.execute(
            "insert into core.committees (jurisdiction_id, chamber_id, name, source_key)"
            " values (%s, %s, %s, %s)",
            (NE, "ne-legislature", name, f"test-roster/{name}"),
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


def events_of(conn: Any, run_id: int) -> list[tuple[str, str]]:
    cur = conn.cursor()
    cur.execute(
        "select b.identifier, e.type from core.bill_events e join core.bills b on b.id = e.bill_id"
        " where e.run_id = %s order by 1, 2",
        (run_id,),
    )
    rows = [(str(r[0]), str(r[1])) for r in cur.fetchall()]
    conn.commit()
    return rows


def deliveries(database: str) -> int:
    c = pg8000.dbapi.connect(host=HOST, database=database, user="kestrel", password="kestrel")
    try:
        cur = c.cursor()
        cur.execute(
            "select case when to_regclass('app.deliveries') is null then 0 else (xpath('/row/c/text()', query_to_xml('select count(*) as c from app.deliveries', false, true, '')))[1]::text::int end"  # noqa: E501
        )
        return int(cur.fetchone()[0])
    finally:
        c.close()


# --- parser --------------------------------------------------------------------------------------


def test_a_window_parses_the_date_time_committee_and_bills() -> None:
    meetings = {m.key: m for m in H.parse(body("hearings-2025-02-10.html"))}
    banking = meetings["20250210:1330:banking-commerce-and-insurance"]
    assert banking.chamber_id == "ne-legislature"
    assert banking.committee_name == "Banking, Commerce and Insurance"
    assert banking.location == "Room 1507"
    assert banking.status == "scheduled"
    assert banking.session_identifier == "109"
    assert banking.starts_at.astimezone(CENTRAL).strftime("%Y-%m-%d %H:%M") == "2025-02-10 13:30"
    assert [i.bill.identifier for i in banking.items if i.bill] == [
        "LB 77",
        "LB 467",
        "LB 457",
        "LB 109",
    ]
    health = meetings["20250212:1330:health-and-human-services"]
    assert health.starts_at.date() == date(2025, 2, 12)
    assert [i.bill.identifier for i in health.items if i.bill] == [
        "LB 481",
        "LB 95",
        "LB 181",
        "LB 217",
        "LB 668",
    ]


def test_the_second_window_parses() -> None:
    meetings = H.parse(body("hearings-2025-02-13.html"))
    assert [m.starts_at.astimezone(CENTRAL).strftime("%Y-%m-%d %H:%M") for m in meetings] == [
        "2025-02-13 13:30"
    ] * 5
    assert meetings[0].committee_name == "Government, Military and Veterans Affairs"
    assert [i.bill.identifier for i in meetings[0].items if i.bill] == [
        "LB 403",
        "LB 560",
        "LB 346",
    ]


# --- live ----------------------------------------------------------------------------------------


def test_a_window_with_no_hearings_parses_to_nothing() -> None:
    # Recorded 2026-12-05 from the live schedule for January 1 to 8, 2025 (K-563). Its notice sits
    # in a card with no date heading; the backfill used to stop there as a changed page.
    assert H.parse(body("hearings-2025-01-01-empty.html")) == []


def test_a_live_run_writes_the_hearings_and_tells_ahead_bills(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    result = run(conn, store, routes(NOW), NOW)
    assert result.status == "succeeded", result.errors
    status, starts, chamber, committee, linked, bills = hearing(
        conn, "ne-legislature:hearing:20250210:1330:banking-commerce-and-insurance"
    )
    assert status == "scheduled" and chamber == "ne-legislature" and linked is True
    assert committee == "Banking, Commerce and Insurance"
    assert starts.astimezone(CENTRAL).strftime("%Y-%m-%d %H:%M") == "2025-02-10 13:30"
    assert bills == ["LB 109", "LB 457", "LB 467", "LB 77"]
    assert ("LB 77", "hearing.scheduled") in events_of(conn, result.run_id)
    assert ("LB 217", "hearing.scheduled") in events_of(conn, result.run_id)


def test_the_same_window_again_writes_nothing(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    run(conn, store, routes(NOW), NOW)
    before = count(conn, "select count(*) from core.hearings")
    again = run(conn, store, routes(NOW), NOW + timedelta(minutes=5))
    assert_idempotent(conn, again)
    assert count(conn, "select count(*) from core.hearings") == before


def test_a_hearing_dropped_from_the_upcoming_window_is_cancelled(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    run(conn, store, routes(NOW), NOW)
    dropped = without("hearings-2025-02-10.html", "20250210:1330:banking-commerce-and-insurance")
    later = NOW + timedelta(minutes=5)
    result = run(conn, store, routes(later, first=dropped), later)
    assert result.status == "succeeded", result.errors
    assert (
        hearing(conn, "ne-legislature:hearing:20250210:1330:banking-commerce-and-insurance")[0]
        == "cancelled"
    )


def test_a_past_hearing_is_left_alone(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    run(conn, store, routes(NOW), NOW)
    after = datetime(2025, 2, 13, 12, 0, tzinfo=UTC)  # 6:00 AM on February 13 in Lincoln
    result = run(
        conn,
        store,
        {
            H.range_url(date(2025, 2, 13), date(2025, 2, 15)): Recorded(
                body("hearings-2025-02-13.html"), "text/html"
            )
        },
        after,
    )
    assert result.status == "succeeded", result.errors
    assert (
        hearing(conn, "ne-legislature:hearing:20250210:1330:banking-commerce-and-insurance")[0]
        == "scheduled"
    )


# --- backfill ------------------------------------------------------------------------------------


def test_the_backfill_is_resumable_and_silent(
    conn: Any, store: LocalRawStore, scratch_db: str
) -> None:
    seed(conn)
    windows = {
        H.range_url(date(2025, 2, 10), date(2025, 2, 12)): Recorded(
            body("hearings-2025-02-10.html"), "text/html"
        ),
        H.range_url(date(2025, 2, 13), date(2025, 2, 15)): Recorded(
            body("hearings-2025-02-13.html"), "text/html"
        ),
    }
    first = B.run(
        conn,
        ReplayHttp(windows),
        store,
        now=NOW,
        start=date(2025, 2, 10),
        end=date(2025, 2, 15),
        limit_windows=1,
        window_days=2,
    )
    assert first.status == "succeeded", first.errors
    assert count(conn, "select count(*) from core.hearings") > 0
    assert load_cursor(conn, B.KEY, NE).value["next"] == "2025-02-13"
    second = B.run(
        conn,
        ReplayHttp(windows),
        store,
        now=NOW,
        end=date(2025, 2, 15),
        limit_windows=1,
        window_days=2,
    )
    assert second.status == "succeeded", second.errors
    assert load_cursor(conn, B.KEY, NE).value["next"] == "2025-02-16"
    assert events_of(conn, first.run_id) == []
    assert events_of(conn, second.run_id) == []
    assert deliveries(scratch_db) == 0
    before = count(conn, "select count(*) from core.hearings")
    again = B.run(
        conn,
        ReplayHttp(windows),
        store,
        now=NOW,
        end=date(2025, 2, 15),
        window_days=2,
    )
    assert_idempotent(conn, again)
    assert count(conn, "select count(*) from core.hearings") == before
