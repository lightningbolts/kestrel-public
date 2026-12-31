"""K-511 New Jersey committee meetings reach core.hearings (decision 0561).

Every payload comes from tests/fixtures/nj_njleg_hearings, recorded once from
njleg.state.nj.us on 2026-12-05; no test calls the site (rule 14). The Assembly list is trimmed
to drop one meeting, as a before-and-after pair.

Checked here: a schedule row parses into its chamber, committee, Eastern start time, status and
posted agenda bills; a live run writes the meetings and tells each stored ahead bill once; the
same lists twice write nothing and record no event; the backfill writes no event and no delivery
and resumes chamber by chamber; a meeting dropped from the schedule is marked cancelled, and a
past one is left alone.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pg8000.dbapi
import pytest
from fast.kit import Recorded, ReplayHttp, assert_idempotent, count
from kestrel_ingest.adapters.nj_njleg import hearings as H
from kestrel_ingest.adapters.nj_njleg import hearings_backfill as B
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import finish_run, start_run
from wa_wslws.conftest import HOST
from wa_wslws.conftest import conn as _conn
from wa_wslws.conftest import scratch_db as _scratch_db
from wa_wslws.conftest import store as _store

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "nj_njleg_hearings"
EASTERN = ZoneInfo("America/New_York")
NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)  # 7:00 AM in Trenton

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


def routes(*, drop_asl: bool = False) -> dict[str, Recorded]:
    a = json.loads(body("schedules-A.json"))
    if drop_asl:
        a[0] = [
            row
            for row in a[0]
            if not (
                row.get("Committee_House") == "ASL"
                and str(row.get("Agenda_Date_Parameter", "")).startswith("2026-12-10")
            )
        ]
    return {
        H.schedules_url("A"): Recorded(json.dumps(a).encode(), "application/json"),
        H.schedules_url("S"): Recorded(body("schedules-S.json"), "application/json"),
    }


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
    run_id = start_run(conn, f"{H.SOURCE}-hearings", H.NJ, kind)
    ctx = RunContext(conn, ReplayHttp(recorded), store, run_id, kind, now, now.date(), True)
    H.step(ctx, live=live, force=force)
    status = "partial" if ctx.errors else "succeeded"
    finish_run(conn, run_id, status, dict(ctx.counts), ctx.errors)
    return RunResult(run_id, status, ctx.counts, ctx.errors)


def seed(conn: Any) -> None:
    H.ensure_session(conn, "222")
    cur = conn.cursor()
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = '222'", (H.NJ,)
    )
    session_id = cur.fetchone()[0]
    bills = [("A", 3080), ("A", 5828), ("A", 5830), ("S", 4728), ("S", 5032)]
    for btype, number in bills:
        cur.execute(
            "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
            " base_number, identifier, title, stage, content_hash, changed_at)"
            " values (%s, %s, %s, %s, %s, %s, %s, 'in_committee', '\\x00', now())",
            (H.NJ, session_id, "nj-lower" if btype == "A" else "nj-upper", btype, number,
             f"{btype} {number}", f"Title of {btype} {number}"),
        )  # fmt: skip
    # The committee comes from the rosters in production; the meeting links to it by name.
    for chamber in ("nj-lower", "nj-upper"):
        conn.cursor().execute(
            "insert into core.committees (jurisdiction_id, chamber_id, name, source_key)"
            " values (%s, %s, %s, %s)",
            (H.NJ, chamber, "Assembly State and Local Government", f"test-roster/{chamber}"),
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


def events_for(conn: Any, run_id: int, key: str) -> list[tuple[str, str]]:
    cur = conn.cursor()
    cur.execute(
        "select b.identifier, e.type from core.bill_events e join core.bills b on b.id = e.bill_id"
        " where e.run_id = %s and e.payload->>'hearing' = %s order by 1, 2",
        (run_id, key),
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


def clear_hearings(conn: Any) -> None:
    conn.cursor().execute("delete from core.hearing_items")
    conn.cursor().execute("delete from core.hearings")
    conn.commit()


# --- parser --------------------------------------------------------------------------------------


def test_a_schedule_parses_status_and_posted_bills() -> None:
    meetings = H.parse_schedules(body("schedules-A.json"))
    by_key = {m.schedule_key: m for m in meetings}
    asl = by_key["ASL:2026-12-10"]
    assert asl.chamber_id == "nj-lower"
    assert asl.committee_name == "Assembly State and Local Government"
    assert asl.status == "changed"
    assert asl.starts_at.astimezone(EASTERN).strftime("%Y-%m-%d %H:%M") == "2026-12-10 13:00"
    assert asl.location.startswith("Committee Room 16")
    assert [i.bill.identifier for i in asl.items] == ["A 5828"]
    cancelled = [m for m in meetings if m.status == "cancelled"]
    assert cancelled and cancelled[0].committee_name == "Assembly Consumer Affairs"
    senate = H.parse_schedules(body("schedules-S.json"))
    assert senate[0].chamber_id == "nj-upper"


# --- live ----------------------------------------------------------------------------------------


def test_a_live_run_writes_the_hearings_and_tells_ahead_bills(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    result = run(conn, store, routes(), NOW)
    assert result.status == "succeeded", result.errors
    status, starts, chamber, committee, linked, bills = hearing(
        conn, "nj-njleg:meeting:ASL:2026-12-10"
    )
    assert status == "changed" and chamber == "nj-lower" and linked is True
    assert committee == "Assembly State and Local Government"
    assert starts.astimezone(EASTERN).strftime("%Y-%m-%d %H:%M") == "2026-12-10 13:00"
    assert bills == ["A 5828"]
    events = events_of(conn, result.run_id)
    assert ("A 5828", "hearing.scheduled") in events
    # A December 3 meeting is history: no event names it.
    assert events_for(conn, result.run_id, "nj-njleg:meeting:ACE:2026-12-03") == []


def test_the_same_lists_again_write_nothing(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    run(conn, store, routes(), NOW)
    before = count(conn, "select count(*) from core.hearings")
    again = run(conn, store, routes(), NOW + timedelta(minutes=5), force=True)
    assert_idempotent(conn, again)
    assert count(conn, "select count(*) from core.hearings") == before


def test_a_meeting_dropped_from_the_schedule_is_cancelled_and_a_past_one_is_left(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    run(conn, store, routes(), NOW)
    result = run(conn, store, routes(drop_asl=True), NOW + timedelta(minutes=5))
    assert result.status == "succeeded", result.errors
    assert hearing(conn, "nj-njleg:meeting:ASL:2026-12-10")[0] == "cancelled"
    # A December 3 meeting keeps its row when the list no longer carries it.
    assert hearing(conn, "nj-njleg:meeting:ACE:2026-12-03")[0] == "changed"


# --- backfill ------------------------------------------------------------------------------------


def test_the_backfill_is_resumable_and_silent(
    conn: Any, store: LocalRawStore, scratch_db: str
) -> None:
    seed(conn)
    clear_hearings(conn)
    first = B.run(conn, ReplayHttp(routes()), store, now=NOW, limit=1)
    assert first.status == "succeeded", first.errors
    first_count = count(conn, "select count(*) from core.hearings")
    assert first_count > 0
    rest = B.run(conn, ReplayHttp(routes()), store, now=NOW)
    assert count(conn, "select count(*) from core.hearings") > first_count
    assert events_of(conn, first.run_id) == []
    assert events_of(conn, rest.run_id) == []
    assert deliveries(scratch_db) == 0
    before = count(conn, "select count(*) from core.hearings")
    again = B.run(conn, ReplayHttp(routes()), store, now=NOW)
    assert_idempotent(conn, again)
    assert count(conn, "select count(*) from core.hearings") == before
