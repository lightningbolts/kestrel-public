"""K-515 Vermont committee meetings reach core.hearings (decision 0565).

Every payload comes from tests/fixtures/vt_legislature_hearings, recorded once from
legislature.vermont.gov/committee on 2026-12-05; no test calls the site (rule 14). The history
fixture keeps two real House Judiciary meetings from January 2025, one with the bill H.2 and a
room in its comment.

Checked here: a committee history parses into its committee, Eastern start time, room and agenda
bills; a live run writes the meetings and tells each stored ahead bill once; the first live pass
is silent; the same answer twice writes nothing and records no event; the backfill writes no event
and no delivery and resumes through its cursor; a meeting dropped from the upcoming list is
marked cancelled, and a past one is left alone.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pg8000.dbapi
import pytest
from fast.kit import Recorded, ReplayHttp, assert_idempotent, count
from kestrel_ingest.adapters.vt_legislature import hearings as H
from kestrel_ingest.adapters.vt_legislature import hearings_backfill as B
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import finish_run, load_cursor, save_cursor, start_run
from wa_wslws.conftest import HOST
from wa_wslws.conftest import conn as _conn
from wa_wslws.conftest import scratch_db as _scratch_db
from wa_wslws.conftest import store as _store

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "vt_legislature_hearings"
EASTERN = ZoneInfo("America/New_York")
NOW = datetime(2025, 1, 16, 5, 0, tzinfo=UTC)  # midnight on January 16 in Montpelier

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


def routes() -> dict[str, Recorded]:
    return {
        H.list_url(2026): Recorded(body("committees-2026.html"), "text/html"),
        H.history_url(2026, "18"): Recorded(body("history-18.json"), "application/json"),
    }


def run(
    conn: Any,
    store: LocalRawStore,
    recorded: dict[str, Recorded],
    now: datetime,
    *,
    live: bool = True,
) -> RunResult:
    kind = "live" if live else "backfill"
    run_id = start_run(conn, f"{H.SOURCE}-hearings", H.VT, kind)
    ctx = RunContext(
        conn,
        ReplayHttp(recorded),
        store,
        run_id,
        kind,
        now,
        now.astimezone(EASTERN).date(),
        True,
    )
    H.step(ctx, live=live)
    status = "partial" if ctx.errors else "succeeded"
    finish_run(conn, run_id, status, dict(ctx.counts), ctx.errors)
    return RunResult(run_id, status, ctx.counts, ctx.errors)


def seed(conn: Any) -> None:
    H.ensure_session(conn, "2025-2026")
    cur = conn.cursor()
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = '2025-2026'",
        (H.VT,),
    )
    session_id = cur.fetchone()[0]
    cur.execute(
        "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
        " base_number, identifier, title, stage, content_hash, changed_at)"
        " values (%s, %s, 'vt-lower', 'H', 2, 'H 2', 'Title of H 2', 'in_committee',"
        " '\\x00', now())",
        (H.VT, session_id),
    )  # fmt: skip
    cur.execute(
        "insert into core.committees (jurisdiction_id, chamber_id, name, source_key)"
        " values (%s, 'vt-lower', 'Judiciary', 'test-roster/vt-lower/Judiciary')",
        (H.VT,),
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


def test_a_committee_history_parses_time_room_and_bills() -> None:
    meetings = {
        m.key: m for m in H.parse_history(body("history-18.json"), year=2026, committee_id="18")
    }
    meeting = meetings["2026:127"]
    assert meeting.chamber_id == "vt-lower"
    assert meeting.committee_name == "Judiciary"
    assert meeting.location == "Room 30"
    assert meeting.status == "scheduled"
    assert meeting.session_identifier == "2025-2026"
    assert meeting.starts_at.astimezone(EASTERN).strftime("%Y-%m-%d %H:%M") == "2025-01-16 09:00"
    assert [i.bill.identifier for i in meeting.items if i.bill] == ["H 2"]
    assert meetings["2026:42"].starts_at.astimezone(EASTERN).strftime("%H:%M") == "09:30"


def test_the_committee_list_parses() -> None:
    assert H.committee_ids(body("committees-2026.html")) == [("18", "Judiciary")]


# --- live ----------------------------------------------------------------------------------------


def test_the_first_live_pass_is_silent(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    result = run(conn, store, routes(), NOW)
    assert result.status == "succeeded", result.errors
    assert count(conn, "select count(*) from core.hearings") > 0
    assert events_of(conn, result.run_id) == []


def test_a_live_run_writes_the_meetings_and_tells_ahead_bills(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    save_cursor(conn, H.KEY, H.VT, Cursor({"complete": True}))
    conn.commit()
    result = run(conn, store, routes(), NOW)
    assert result.status == "succeeded", result.errors
    status, starts, chamber, committee, linked, bills = hearing(
        conn, "vt-legislature:hearing:2026:127"
    )
    assert status == "scheduled" and chamber == "vt-lower" and linked is True
    assert committee == "Judiciary"
    assert starts.astimezone(EASTERN).strftime("%Y-%m-%d %H:%M") == "2025-01-16 09:00"
    assert bills == ["H 2"]
    assert ("H 2", "hearing.scheduled") in events_of(conn, result.run_id)


def test_the_same_history_again_writes_nothing(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    save_cursor(conn, H.KEY, H.VT, Cursor({"complete": True}))
    conn.commit()
    run(conn, store, routes(), NOW)
    before = count(conn, "select count(*) from core.hearings")
    again = run(conn, store, routes(), NOW + timedelta(minutes=5))
    assert_idempotent(conn, again)
    assert count(conn, "select count(*) from core.hearings") == before


def test_a_meeting_dropped_from_the_upcoming_list_is_cancelled(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    save_cursor(conn, H.KEY, H.VT, Cursor({"complete": True}))
    conn.commit()
    run(conn, store, routes(), NOW)
    later = NOW + timedelta(minutes=5)
    run_id = start_run(conn, f"{H.SOURCE}-hearings", H.VT, "live")
    ctx = RunContext(
        conn,
        ReplayHttp(routes()),
        store,
        run_id,
        "live",
        later,
        later.astimezone(EASTERN).date(),
        True,
    )
    present, ok = H._read_committee(ctx, 2026, "18", live=True)
    assert ok
    present.discard("vt-legislature:hearing:2026:127")
    H._cancel(ctx, present)
    finish_run(conn, run_id, "succeeded", dict(ctx.counts), ctx.errors)
    assert hearing(conn, "vt-legislature:hearing:2026:127")[0] == "cancelled"


def test_a_past_meeting_is_left_alone(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    save_cursor(conn, H.KEY, H.VT, Cursor({"complete": True}))
    conn.commit()
    run(conn, store, routes(), NOW)
    after = datetime(2025, 1, 17, 5, 0, tzinfo=UTC)  # midnight on January 17 in Montpelier
    run_id = start_run(conn, f"{H.SOURCE}-hearings", H.VT, "live")
    ctx = RunContext(
        conn,
        ReplayHttp(routes()),
        store,
        run_id,
        "live",
        after,
        after.astimezone(EASTERN).date(),
        True,
    )
    present, ok = H._read_committee(ctx, 2026, "18", live=True)
    assert ok
    present.discard("vt-legislature:hearing:2026:127")
    H._cancel(ctx, present)
    finish_run(conn, run_id, "succeeded", dict(ctx.counts), ctx.errors)
    assert hearing(conn, "vt-legislature:hearing:2026:127")[0] == "scheduled"


# --- backfill ------------------------------------------------------------------------------------


def test_the_backfill_is_resumable_and_silent(
    conn: Any, store: LocalRawStore, scratch_db: str
) -> None:
    seed(conn)
    first = B.run(conn, ReplayHttp(routes()), store, now=NOW, limit_committees=1)
    assert first.status == "succeeded", first.errors
    assert count(conn, "select count(*) from core.hearings") > 0
    assert load_cursor(conn, B.KEY, H.VT).value["index"] == 1
    second = B.run(conn, ReplayHttp(routes()), store, now=NOW, limit_committees=1)
    assert second.status == "succeeded", second.errors
    assert events_of(conn, first.run_id) == []
    assert events_of(conn, second.run_id) == []
    assert deliveries(scratch_db) == 0
    before = count(conn, "select count(*) from core.hearings")
    again = B.run(conn, ReplayHttp(routes()), store, now=NOW)
    assert_idempotent(conn, again)
    assert count(conn, "select count(*) from core.hearings") == before
