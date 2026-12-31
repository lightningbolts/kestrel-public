"""K-515 Wyoming committee meetings reach core.hearings (decision 0565).

Every payload comes from tests/fixtures/wy_wyoleg_hearings, recorded once from
api.wyoleg.gov/v2/Calendar/Events on 2026-12-05; no test calls the site (rule 14). The January
15 fixture keeps two January 16 committee meetings (one revised), a floor session and a holiday;
the February 10 fixture keeps two February committee meetings and a conference committee.

Checked here: a calendar answer parses into its committee, chamber, Mountain start, room, status
and agenda bills; a live run writes the meetings and tells each stored ahead bill once; the same
answer twice writes nothing and records no event; the backfill writes no event and no delivery
and resumes through its cursor; a meeting dropped from the upcoming list is marked cancelled, and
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
from kestrel_ingest.adapters.wy_wyoleg import hearings as H
from kestrel_ingest.adapters.wy_wyoleg import hearings_backfill as B
from kestrel_ingest.adapters.wy_wyoleg.parse import SOURCE, WY
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import finish_run, load_cursor, start_run
from wa_wslws.conftest import HOST
from wa_wslws.conftest import conn as _conn
from wa_wslws.conftest import scratch_db as _scratch_db
from wa_wslws.conftest import store as _store

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "wy_wyoleg_hearings"
MOUNTAIN = ZoneInfo("America/Denver")
NOW = datetime(2025, 1, 15, 12, 0, tzinfo=UTC)  # 5:00 AM on January 15 in Cheyenne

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
        H.events_url(date(2025, 1, 15)): Recorded(
            body("events-2025-01-15.json"), "application/json"
        ),
        H.events_url(date(2025, 2, 10)): Recorded(
            body("events-2025-02-10.json"), "application/json"
        ),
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
    run_id = start_run(conn, f"{SOURCE}-hearings", WY, kind)
    ctx = RunContext(
        conn,
        ReplayHttp(recorded),
        store,
        run_id,
        kind,
        now,
        now.astimezone(MOUNTAIN).date(),
        True,
    )
    H.step(ctx, live=live)
    status = "partial" if ctx.errors else "succeeded"
    finish_run(conn, run_id, status, dict(ctx.counts), ctx.errors)
    return RunResult(run_id, status, ctx.counts, ctx.errors)


def seed(conn: Any) -> None:
    H.ensure_session(conn, 2025)
    cur = conn.cursor()
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = '2025'",
        (WY,),
    )
    session_id = cur.fetchone()[0]
    for chamber, kind, number in (
        ("wy-upper", "SF", 25),
        ("wy-upper", "SF", 32),
        ("wy-upper", "SF", 33),
        ("wy-lower", "HB", 45),
        ("wy-lower", "HB", 73),
        ("wy-lower", "SF", 15),
        ("wy-upper", "HB", 86),
    ):
        cur.execute(
            "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
            " base_number, identifier, title, stage, content_hash, changed_at)"
            " values (%s, %s, %s, %s, %s, %s, %s, 'in_committee', '\\x00', now())",
            (
                WY,
                session_id,
                chamber,
                kind,
                number,
                f"{kind} {number}",
                f"Title of {kind} {number}",
            ),
        )  # fmt: skip
    for chamber, name in (
        ("wy-upper", "Transportation, Highways & Military Affairs"),
        ("wy-lower", "Travel, Recreation, Wildlife & Cultural Resources"),
        ("wy-lower", "Minerals, Business & Economic Development"),
        ("wy-upper", "Appropriations"),
    ):
        cur.execute(
            "insert into core.committees (jurisdiction_id, chamber_id, name, source_key)"
            " values (%s, %s, %s, %s)",
            (WY, chamber, name, f"test-roster/{chamber}/{name}"),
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


def test_a_calendar_answer_parses_committees_times_and_bills() -> None:
    meetings = {m.key: m for m in H.parse(body("events-2025-01-15.json"))}
    transport = meetings["14341"]
    assert transport.chamber_id == "wy-upper"
    assert transport.committee_name == "Transportation, Highways & Military Affairs"
    assert transport.kind == "committee"
    assert transport.status == "scheduled"
    assert transport.location == "Capitol Extension, Room W002 & Online, Cheyenne"
    assert transport.session_identifier == "2025"
    assert transport.starts_at.astimezone(MOUNTAIN).strftime("%Y-%m-%d %H:%M") == "2025-01-16 08:00"
    assert [i.bill.identifier for i in transport.items if i.bill] == ["SF 25", "SF 32", "SF 33"]
    revised = meetings["14355"]
    assert revised.status == "changed"
    assert revised.chamber_id == "wy-lower"
    assert [i.bill.identifier for i in revised.items if i.bill] == ["HB 45", "HB 73", "HB 5"]


def test_floor_sessions_and_holidays_are_not_hearings() -> None:
    keys = {m.key for m in H.parse(body("events-2025-01-15.json"))}
    assert keys == {"14341", "14355"}


def test_a_february_answer_parses_its_revised_meetings() -> None:
    meetings = {m.key: m for m in H.parse(body("events-2025-02-10.json"))}
    assert set(meetings) == {"14612", "14623"}
    assert meetings["14623"].status == "changed"
    assert meetings["14623"].chamber_id == "wy-upper"
    assert [i.bill.identifier for i in meetings["14623"].items if i.bill] == [
        "HB 86",
        "HB 97",
        "HJ 1",
        "HB 166",
        "HB 199",
    ]


# --- live ----------------------------------------------------------------------------------------


def test_a_live_run_writes_the_meetings_and_tells_ahead_bills(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    result = run(conn, store, routes(), NOW)
    assert result.status == "succeeded", result.errors
    status, starts, chamber, committee, linked, bills = hearing(conn, "wy-wyoleg:hearing:14341")
    assert status == "scheduled" and chamber == "wy-upper" and linked is True
    assert committee == "Transportation, Highways & Military Affairs"
    assert starts.astimezone(MOUNTAIN).strftime("%Y-%m-%d %H:%M") == "2025-01-16 08:00"
    assert bills == ["SF 25", "SF 32", "SF 33"]
    assert ("SF 25", "hearing.scheduled") in events_of(conn, result.run_id)
    assert hearing(conn, "wy-wyoleg:hearing:14355")[0] == "changed"


def test_the_same_answer_again_writes_nothing(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    run(conn, store, routes(), NOW)
    before = count(conn, "select count(*) from core.hearings")
    again = run(conn, store, routes(), NOW + timedelta(minutes=5))
    assert_idempotent(conn, again)
    assert count(conn, "select count(*) from core.hearings") == before


def test_a_meeting_dropped_from_the_upcoming_list_is_cancelled(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    run(conn, store, routes(), NOW)
    later = NOW + timedelta(minutes=5)
    run_id = start_run(conn, f"{SOURCE}-hearings", WY, "live")
    ctx = RunContext(
        conn,
        ReplayHttp(routes()),
        store,
        run_id,
        "live",
        later,
        later.astimezone(MOUNTAIN).date(),
        True,
    )
    present, ok = H._read(ctx, date(2025, 1, 15), live=True)
    assert ok
    present.discard("wy-wyoleg:hearing:14341")
    H._cancel(ctx, present)
    finish_run(conn, run_id, "succeeded", dict(ctx.counts), ctx.errors)
    assert hearing(conn, "wy-wyoleg:hearing:14341")[0] == "cancelled"


def test_a_past_meeting_is_left_alone(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    run(conn, store, routes(), NOW)
    after = datetime(2025, 1, 17, 12, 0, tzinfo=UTC)  # 5:00 AM on January 17 in Cheyenne
    run_id = start_run(conn, f"{SOURCE}-hearings", WY, "live")
    ctx = RunContext(
        conn,
        ReplayHttp(routes()),
        store,
        run_id,
        "live",
        after,
        after.astimezone(MOUNTAIN).date(),
        True,
    )
    present, ok = H._read(ctx, date(2025, 1, 15), live=True)
    assert ok
    present.discard("wy-wyoleg:hearing:14341")
    H._cancel(ctx, present)
    finish_run(conn, run_id, "succeeded", dict(ctx.counts), ctx.errors)
    assert hearing(conn, "wy-wyoleg:hearing:14341")[0] == "scheduled"


# --- backfill ------------------------------------------------------------------------------------


def test_the_backfill_is_resumable_and_silent(
    conn: Any, store: LocalRawStore, scratch_db: str
) -> None:
    seed(conn)
    first = B.run(
        conn,
        ReplayHttp(routes()),
        store,
        now=NOW,
        start=date(2025, 1, 1),
        end=date(2025, 2, 28),
        limit_months=1,
        probe_day=15,
    )
    assert first.status == "succeeded", first.errors
    assert count(conn, "select count(*) from core.hearings") > 0
    assert load_cursor(conn, B.KEY, WY).value["next"] == "2025-02-01"
    second = B.run(
        conn,
        ReplayHttp(routes()),
        store,
        now=NOW,
        end=date(2025, 2, 28),
        limit_months=1,
        probe_day=10,
    )
    assert second.status == "succeeded", second.errors
    assert load_cursor(conn, B.KEY, WY).value["next"] == "2025-03-01"
    assert events_of(conn, first.run_id) == []
    assert events_of(conn, second.run_id) == []
    assert deliveries(scratch_db) == 0
    before = count(conn, "select count(*) from core.hearings")
    again = B.run(conn, ReplayHttp(routes()), store, now=NOW, end=date(2025, 2, 28))
    assert_idempotent(conn, again)
    assert count(conn, "select count(*) from core.hearings") == before
