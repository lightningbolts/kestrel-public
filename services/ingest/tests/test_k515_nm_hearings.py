"""K-515 New Mexico committee hearings reach core.hearings (decision 0565).

Every payload comes from tests/fixtures/nm_nmlegis_hearings, recorded once from nmlegis.gov on
2026-12-05; no test calls the site (rule 14). The February 4, 2025 House and Senate schedules are
the real published PDFs for that day; the February 14 revised House Judiciary agenda is a real
individual agenda with a "Revised" marker.

Checked here: a schedule parses into its committee, Mountain start time, room and agenda bills; a
revised agenda is `changed`; a live run writes the meetings and tells each stored ahead bill once;
the same schedules twice write nothing and record no event; the backfill writes no event and no
delivery and resumes through its cursor; a meeting dropped from the upcoming list is marked
cancelled, and a past one is left alone.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pg8000.dbapi
import pytest
from fast.kit import Recorded, ReplayHttp, assert_idempotent, count
from kestrel_ingest.adapters.nm_nmlegis import hearings as H
from kestrel_ingest.adapters.nm_nmlegis import hearings_backfill as B
from kestrel_ingest.adapters.nm_nmlegis.listing import NM, SOURCE
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import finish_run, load_cursor, start_run
from wa_wslws.conftest import HOST
from wa_wslws.conftest import conn as _conn
from wa_wslws.conftest import scratch_db as _scratch_db
from wa_wslws.conftest import store as _store

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "nm_nmlegis_hearings"
MOUNTAIN = ZoneInfo("America/Denver")
NOW = datetime(2025, 2, 4, 12, 0, tzinfo=UTC)  # 5:00 AM on February 4 in Santa Fe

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


def routes(now: datetime) -> dict[str, Recorded]:
    return {
        H.archive_url(now.year): Recorded(body("archive-2025.html"), "text/html"),
        H.schedule_url("House", date(2025, 2, 4)): Recorded(
            body("house-2025-02-04.pdf"), "application/pdf"
        ),
        H.schedule_url("Senate", date(2025, 2, 4)): Recorded(
            body("senate-2025-02-04.pdf"), "application/pdf"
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
    run_id = start_run(conn, f"{SOURCE}-hearings", NM, kind)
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
        (NM,),
    )
    session_id = cur.fetchone()[0]
    for chamber, kind, number in (
        ("nm-lower", "HB", 92),
        ("nm-lower", "HJM", 1),
        ("nm-lower", "HB", 28),
        ("nm-upper", "SB", 23),
    ):
        cur.execute(
            "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
            " base_number, identifier, title, stage, content_hash, changed_at)"
            " values (%s, %s, %s, %s, %s, %s, %s, 'in_committee', '\\x00', now())",
            (
                NM,
                session_id,
                chamber,
                kind,
                number,
                f"{kind} {number}",
                f"Title of {kind} {number}",
            ),
        )  # fmt: skip
    for chamber, name in (
        ("nm-lower", "Agriculture, Acequias & Water Resources"),
        ("nm-lower", "Consumer & Public Affairs"),
        ("nm-lower", "Judiciary"),
        ("nm-upper", "Finance"),
        ("nm-upper", "Conservation"),
    ):
        cur.execute(
            "insert into core.committees (jurisdiction_id, chamber_id, name, source_key)"
            " values (%s, %s, %s, %s)",
            (NM, chamber, name, f"test-roster/{chamber}/{name}"),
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


def test_a_house_schedule_parses_committee_time_room_and_bills() -> None:
    meetings = {
        m.key: m
        for m in H.parse(
            body("house-2025-02-04.pdf"),
            chamber="House",
            url=H.schedule_url("House", date(2025, 2, 4)),
        )
    }
    agriculture = meetings["20250204:0900:agriculture-acequias-water-resources"]
    assert agriculture.chamber_id == "nm-lower"
    assert agriculture.committee_name == "Agriculture, Acequias & Water Resources"
    assert agriculture.location == "315"
    assert agriculture.session_identifier == "2025"
    assert (
        agriculture.starts_at.astimezone(MOUNTAIN).strftime("%Y-%m-%d %H:%M") == "2025-02-04 09:00"
    )
    assert [i.bill.identifier for i in agriculture.items if i.bill] == [
        "HB 92",
        "HB 28",
        "HJM 1",
        "HB 150",
    ]
    future = meetings["20250205:1330:judiciary"]
    assert future.starts_at.date() == date(2025, 2, 5)
    assert [i.bill.identifier for i in future.items if i.bill] == [
        "HB 12",
        "HB 198",
        "HB 209",
        "HB 216",
        "HB 147",
    ]


def test_a_senate_schedule_parses_its_chamber_and_bills() -> None:
    meetings = {
        m.key: m
        for m in H.parse(
            body("senate-2025-02-04.pdf"),
            chamber="Senate",
            url=H.schedule_url("Senate", date(2025, 2, 4)),
        )
    }
    conservation = meetings["20250204:0900:conservation"]
    assert conservation.chamber_id == "nm-upper"
    assert conservation.committee_name == "Conservation"
    assert (
        conservation.starts_at.astimezone(MOUNTAIN).strftime("%Y-%m-%d %H:%M") == "2025-02-04 09:00"
    )
    assert [i.bill.identifier for i in conservation.items if i.bill] == [
        "SB 23",
        "SB 29",
        "SB 33",
        "SB 34",
        "SB 47",
    ]


def test_a_revised_agenda_is_changed() -> None:
    meetings = H.parse(
        body("revised-agenda-2025-02-14.pdf"),
        chamber="House",
        url="https://www.nmlegis.gov/Agendas/Standing/HJCageFeb14.25.pdf",
    )
    assert len(meetings) == 1
    assert meetings[0].status == "changed"
    assert meetings[0].key == "20250214:1330:judiciary"
    assert [i.bill.identifier for i in meetings[0].items if i.bill] == [
        "HB 160",
        "HJR 1",
        "HB 256",
        "HJR 2",
        "HB 140",
    ]


# --- live ----------------------------------------------------------------------------------------


def test_a_live_run_writes_the_hearings_and_tells_ahead_bills(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    result = run(conn, store, routes(NOW), NOW)
    assert result.status == "succeeded", result.errors
    status, starts, chamber, committee, linked, bills = hearing(
        conn, "nm-nmlegis:hearing:20250204:0900:agriculture-acequias-water-resources"
    )
    assert status == "scheduled" and chamber == "nm-lower" and linked is True
    assert committee == "Agriculture, Acequias & Water Resources"
    assert starts.astimezone(MOUNTAIN).strftime("%Y-%m-%d %H:%M") == "2025-02-04 09:00"
    assert bills == ["HB 28", "HB 92", "HJM 1"]
    assert ("HB 92", "hearing.scheduled") in events_of(conn, result.run_id)
    assert ("SB 23", "hearing.scheduled") in events_of(conn, result.run_id)


def test_the_same_schedules_again_write_nothing(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    run(conn, store, routes(NOW), NOW)
    before = count(conn, "select count(*) from core.hearings")
    again = run(conn, store, routes(NOW), NOW + timedelta(minutes=5))
    assert_idempotent(conn, again)
    assert count(conn, "select count(*) from core.hearings") == before


def test_a_hearing_dropped_from_the_upcoming_list_is_cancelled(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    run(conn, store, routes(NOW), NOW)
    later = NOW + timedelta(minutes=5)
    run_id = start_run(conn, f"{SOURCE}-hearings", NM, "live")
    ctx = RunContext(
        conn,
        ReplayHttp(routes(later)),
        store,
        run_id,
        "live",
        later,
        later.astimezone(MOUNTAIN).date(),
        True,
    )
    present, ok = H._read_schedule(
        ctx, "House", H.schedule_url("House", date(2025, 2, 4)), date(2025, 2, 4), live=True
    )
    assert ok
    present.discard("nm-nmlegis:hearing:20250204:1330:consumer-public-affairs")
    H._cancel(ctx, present)
    finish_run(conn, run_id, "succeeded", dict(ctx.counts), ctx.errors)
    assert (
        hearing(conn, "nm-nmlegis:hearing:20250204:1330:consumer-public-affairs")[0] == "cancelled"
    )


def test_a_past_hearing_is_left_alone(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    run(conn, store, routes(NOW), NOW)
    after = datetime(2025, 2, 5, 12, 0, tzinfo=UTC)  # 5:00 AM on February 5 in Santa Fe
    run_id = start_run(conn, f"{SOURCE}-hearings", NM, "live")
    ctx = RunContext(
        conn,
        ReplayHttp(routes(after)),
        store,
        run_id,
        "live",
        after,
        after.astimezone(MOUNTAIN).date(),
        True,
    )
    present, ok = H._read_schedule(
        ctx, "House", H.schedule_url("House", date(2025, 2, 4)), date(2025, 2, 4), live=True
    )
    assert ok
    present.discard("nm-nmlegis:hearing:20250204:0900:agriculture-acequias-water-resources")
    H._cancel(ctx, present)
    finish_run(conn, run_id, "succeeded", dict(ctx.counts), ctx.errors)
    assert (
        hearing(conn, "nm-nmlegis:hearing:20250204:0900:agriculture-acequias-water-resources")[0]
        == "scheduled"
    )


# --- backfill ------------------------------------------------------------------------------------


def test_the_backfill_is_resumable_and_silent(
    conn: Any, store: LocalRawStore, scratch_db: str
) -> None:
    seed(conn)
    first = B.run(
        conn,
        ReplayHttp(routes(NOW)),
        store,
        now=NOW,
        start_year=2025,
        end_year=2025,
        limit_pdfs=1,
    )
    assert first.status == "succeeded", first.errors
    assert count(conn, "select count(*) from core.hearings") > 0
    assert load_cursor(conn, B.KEY, NM).value["index"] == 1
    second = B.run(
        conn,
        ReplayHttp(routes(NOW)),
        store,
        now=NOW,
        end_year=2025,
        limit_pdfs=1,
    )
    assert second.status == "succeeded", second.errors
    assert load_cursor(conn, B.KEY, NM).value["year"] == 2026
    assert events_of(conn, first.run_id) == []
    assert events_of(conn, second.run_id) == []
    assert deliveries(scratch_db) == 0
    before = count(conn, "select count(*) from core.hearings")
    again = B.run(conn, ReplayHttp(routes(NOW)), store, now=NOW, end_year=2025)
    assert_idempotent(conn, again)
    assert count(conn, "select count(*) from core.hearings") == before
