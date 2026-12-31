"""K-513 Kansas committee hearings reach core.hearings (decision 0563).

Every row comes from tests/fixtures/ks_kslegislature_hearings/hearings-2026.json, recorded once
from the KLISS API on 2026-12-05; no test calls the site (rule 14). The recording holds 23 rows
of the 2025-2026 biennium: meetings with several bills, a cancelled one, one with an empty
committee (skipped), a continuation, and the 2025 rows.

Checked here: a page parses into meetings with the committee, Central time, chamber, status and
agenda bills; a live run writes the meetings and tells each stored ahead bill once; the same page
twice writes nothing and records no event; the backfill writes no event and no delivery and
resumes through its cursor; a meeting dropped from the upcoming rows is marked cancelled, and a
past one is left alone.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pg8000.dbapi
import pytest
from fast.kit import Recorded, ReplayHttp, assert_idempotent, count
from kestrel_ingest.adapters.ks_kslegislature import hearings as H
from kestrel_ingest.adapters.ks_kslegislature import hearings_backfill as B
from kestrel_ingest.adapters.ks_kslegislature.live import ensure_ks
from kestrel_ingest.adapters.ks_kslegislature.parse import KS, SOURCE
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import finish_run, load_cursor, start_run
from wa_wslws.conftest import HOST
from wa_wslws.conftest import conn as _conn
from wa_wslws.conftest import scratch_db as _scratch_db
from wa_wslws.conftest import store as _store

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "ks_kslegislature_hearings"
CENTRAL = ZoneInfo("America/Chicago")
NOW = datetime(2026, 3, 12, 12, 0, tzinfo=UTC)  # 7:00 AM on March 12 in Topeka
BIENNIUM = "b2025_26"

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


def recorded() -> dict[str, Any]:
    return json.loads((FIXTURES / "hearings-2026.json").read_bytes())


def body() -> bytes:
    return (FIXTURES / "hearings-2026.json").read_bytes()


def without(committee: str, day: str, clock: str) -> bytes:
    data = recorded()
    keep = [
        r
        for r in data["results"]
        if not (
            r["committee_kpid"] == committee
            and r["hearing_date"] == day
            and r["hearing_time"] == clock
        )
    ]
    data["results"] = keep
    data["count"] = len(keep)
    return json.dumps(data).encode()


def routes(*, page: bytes | None = None) -> dict[str, Recorded]:
    return {
        H.hearings_url(BIENNIUM, 0, H.PAGE): Recorded(page or body(), "application/json"),
    }


def paged(size: int) -> dict[str, Recorded]:
    data = recorded()
    rows = data["results"]
    out: dict[str, Recorded] = {}
    for offset in range(0, len(rows), size):
        end = offset + size
        page = {
            "count": len(rows),
            "next_offset": end if end < len(rows) else None,
            "previous_offset": max(0, offset - size) if offset else None,
            "results": rows[offset:end],
        }
        out[H.hearings_url(BIENNIUM, offset, size)] = Recorded(
            json.dumps(page).encode(), "application/json"
        )
    return out


def run(
    conn: Any,
    store: LocalRawStore,
    recorded_pages: dict[str, Recorded],
    now: datetime,
    *,
    live: bool = True,
) -> RunResult:
    kind = "live" if live else "backfill"
    run_id = start_run(conn, f"{SOURCE}-hearings", KS, kind)
    ctx = RunContext(conn, ReplayHttp(recorded_pages), store, run_id, kind, now, now.date(), True)
    H.step(ctx, live=live)
    status = "partial" if ctx.errors else "succeeded"
    finish_run(conn, run_id, status, dict(ctx.counts), ctx.errors)
    return RunResult(run_id, status, ctx.counts, ctx.errors)


def seed(conn: Any) -> None:
    ensure_ks(conn, BIENNIUM)
    cur = conn.cursor()
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = '2025-2026'",
        (KS,),
    )
    session_id = cur.fetchone()[0]
    numbers = (
        ("HB", 2781),
        ("SB", 439),
        ("HB", 2613),
        ("HB", 2537),
        ("HB", 2651),
        ("SB", 413),
        ("HB", 2594),
        ("HB", 2518),
        ("HB", 2521),
        ("SB", 361),
        ("HB", 2792),
        ("SB", 321),
        ("HB", 2618),
        ("HB", 2482),
        ("HB", 2647),
        ("HB", 2471),
        ("HB", 2583),
        ("HB", 2007),
        ("HB", 2011),
        ("HB", 2020),
    )
    for bill_type, number in numbers:
        cur.execute(
            "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
            " base_number, identifier, title, stage, content_hash, changed_at)"
            " values (%s, %s, %s, %s, %s, %s, %s, 'in_committee', '\\x00', now())",
            (
                KS,
                session_id,
                "ks-lower" if bill_type == "HB" else "ks-upper",
                bill_type,
                number,
                f"{bill_type} {number}",
                f"Title of {bill_type} {number}",
            ),
        )  # fmt: skip
    for chamber, name in (
        ("ks-upper", "Ways and Means"),
        ("ks-upper", "Judiciary"),
        ("ks-lower", "Judiciary"),
        ("ks-lower", "Transportation"),
        ("ks-upper", "Transportation"),
        ("ks-lower", "Education"),
        ("ks-upper", "Education"),
        ("ks-lower", "Taxation"),
        ("ks-lower", "Elections"),
    ):
        cur.execute(
            "insert into core.committees (jurisdiction_id, chamber_id, name, source_key)"
            " values (%s, %s, %s, %s)",
            (KS, chamber, name, f"test-roster/{chamber}/{name}"),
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


def clear_hearings(conn: Any) -> None:
    conn.cursor().execute("delete from core.hearing_items")
    conn.cursor().execute("delete from core.hearings")
    conn.commit()


# --- parser --------------------------------------------------------------------------------------


def test_a_page_parses_meetings_time_status_and_bills() -> None:
    meetings = {m.key: m for m in H.parse(body(), BIENNIUM)}
    judiciary = meetings["ctte_s_jud_1:20260317:1030"]
    assert judiciary.chamber_id == "ks-upper"
    assert judiciary.committee_name == "Judiciary"
    assert judiciary.status == "scheduled"
    assert judiciary.location == "346-S"
    assert judiciary.starts_at.astimezone(CENTRAL).strftime("%Y-%m-%d %H:%M") == "2026-03-17 10:30"
    assert [i.bill.identifier for i in judiciary.items if i.bill] == [
        "HB 2613",
        "HB 2537",
        "HB 2651",
    ]
    cancelled = meetings["ctte_h_jud_1:20260311:1530"]
    assert cancelled.status == "cancelled"
    assert cancelled.chamber_id == "ks-lower"
    # One cancelled bill does not cancel a meeting that still has a scheduled one.
    assert meetings["ctte_h_trnsprt_1:20260310:1330"].status == "scheduled"
    assert meetings["ctte_h_trnsprt_1:20260310:1330"].session_identifier == "2025-2026"
    # A row with no committee is skipped.
    assert "ctte_s_trnsprt_1:20260310:0830" in meetings


# --- live ----------------------------------------------------------------------------------------


def test_a_live_run_writes_the_hearings_and_tells_ahead_bills(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    result = run(conn, store, routes(), NOW)
    assert result.status == "succeeded", result.errors
    status, starts, chamber, committee, linked, bills = hearing(
        conn, "ks-kslegislature:hearing:ctte_s_jud_1:20260317:1030"
    )
    assert status == "scheduled" and chamber == "ks-upper" and linked is True
    assert committee == "Judiciary"
    assert starts.astimezone(CENTRAL).strftime("%Y-%m-%d %H:%M") == "2026-03-17 10:30"
    assert bills == ["HB 2537", "HB 2613", "HB 2651"]
    events = events_of(conn, result.run_id)
    assert ("HB 2613", "hearing.scheduled") in events
    # A meeting already past is written, but it is not news.
    assert ("HB 2594", "hearing.scheduled") not in events


def test_the_same_page_again_writes_nothing(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    run(conn, store, routes(), NOW)
    before = count(conn, "select count(*) from core.hearings")
    again = run(conn, store, routes(), NOW + timedelta(minutes=5))
    assert_idempotent(conn, again)
    assert count(conn, "select count(*) from core.hearings") == before


def test_a_meeting_dropped_from_the_upcoming_rows_is_cancelled(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    run(conn, store, routes(), NOW)
    dropped = without("ctte_h_trnsprt_1", "2026-03-17", "1:30 PM")
    later = NOW + timedelta(minutes=5)
    result = run(conn, store, routes(page=dropped), later)
    assert result.status == "succeeded", result.errors
    assert hearing(conn, "ks-kslegislature:hearing:ctte_h_trnsprt_1:20260317:1330")[0] == (
        "cancelled"
    )


def test_a_past_meeting_is_left_alone(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    after = datetime(2026, 3, 18, 23, 0, tzinfo=UTC)  # 6:00 PM on March 18 in Topeka
    run(conn, store, routes(), after)
    dropped = without("ctte_h_trnsprt_1", "2026-03-17", "1:30 PM")
    later = after + timedelta(minutes=5)
    result = run(conn, store, routes(page=dropped), later)
    assert result.status == "succeeded", result.errors
    key = "ks-kslegislature:hearing:ctte_h_trnsprt_1:20260317:1330"
    assert hearing(conn, key)[0] == "scheduled"


# --- backfill ------------------------------------------------------------------------------------


def test_the_backfill_is_resumable_and_silent(
    conn: Any, store: LocalRawStore, scratch_db: str
) -> None:
    seed(conn)
    clear_hearings(conn)
    pages = paged(2)
    first = B.run(
        conn,
        ReplayHttp(pages),
        store,
        now=NOW,
        end=date(2026, 3, 12),
        limit_pages=3,
        page=2,
    )
    assert first.status == "succeeded", first.errors
    assert count(conn, "select count(*) from core.hearings") > 0
    cursor = load_cursor(conn, B.KEY, KS).value
    assert (cursor["biennium"], cursor["offset"]) == ("b2025_26", 6)
    rest = B.run(conn, ReplayHttp(pages), store, now=NOW, end=date(2026, 3, 12), page=2)
    assert rest.status == "succeeded", rest.errors
    assert load_cursor(conn, B.KEY, KS).value["biennium"] == "b2027_28"
    assert events_of(conn, first.run_id) == []
    assert events_of(conn, rest.run_id) == []
    assert deliveries(scratch_db) == 0
    before = count(conn, "select count(*) from core.hearings")
    again = B.run(conn, ReplayHttp(pages), store, now=NOW, end=date(2026, 3, 12), page=2)
    assert_idempotent(conn, again)
    assert count(conn, "select count(*) from core.hearings") == before
