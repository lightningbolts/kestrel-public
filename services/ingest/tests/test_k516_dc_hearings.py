"""K-516 DC Council hearings reach core.hearings (decision 0566).

Every event comes from tests/fixtures/dc_lims_hearings, recorded once from
dccouncil.gov/wp-json/tribe/events on 2026-12-05; no test calls the site (rule 14). The
recording is a subset of the real 2025 events: a public hearing that names two bills, a
performance oversight hearing the Council cancelled, a joint roundtable, a Committee of the
Whole hearing that names a resolution, and past hearings. LIMS is not used (robots.txt forbids
it; decision 0045).

Checked here: the events parse into their committee, Eastern time, chamber, status, session and
agenda bills; a live run writes the hearings and tells each stored ahead bill once; the same
payload twice writes nothing and records no event; the backfill writes no event and no delivery
and resumes through its cursor; a hearing dropped from the upcoming window is marked cancelled,
and a past one is left alone.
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
from kestrel_ingest.adapters.dc_lims import hearings as H
from kestrel_ingest.adapters.dc_lims import hearings_backfill as B
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import finish_run, load_cursor, start_run
from wa_wslws.conftest import HOST
from wa_wslws.conftest import conn as _conn
from wa_wslws.conftest import scratch_db as _scratch_db
from wa_wslws.conftest import store as _store

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "dc_lims_hearings"
EASTERN = ZoneInfo("America/New_York")
NOW = datetime(2025, 2, 1, 17, 0, tzinfo=UTC)  # noon on February 1 in Washington
_COUNCIL = "dc-council:hearing:"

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


def live_url(now: datetime) -> str:
    day = now.astimezone(EASTERN).date()
    return H.events_url(day - timedelta(days=14), day + timedelta(days=120), 1)


def routes(now: datetime, *, live: bytes | None = None) -> dict[str, Recorded]:
    return {live_url(now): Recorded(live or body("events-live.json"), "application/json")}


def without_live(event_id: int) -> bytes:
    data = json.loads(body("events-live.json"))
    data["events"] = [e for e in data["events"] if e["id"] != event_id]
    data["total"] = len(data["events"])
    return json.dumps(data).encode()


def run(
    conn: Any,
    store: LocalRawStore,
    recorded: dict[str, Recorded],
    now: datetime,
    *,
    live: bool = True,
) -> RunResult:
    kind = "live" if live else "backfill"
    run_id = start_run(conn, H.SOURCE, H.JURISDICTION, kind)
    ctx = RunContext(conn, ReplayHttp(recorded), store, run_id, kind, now, now.date(), True)
    H.step(ctx, live=live)
    status = "partial" if ctx.errors else "succeeded"
    finish_run(conn, run_id, status, dict(ctx.counts), ctx.errors)
    return RunResult(run_id, status, ctx.counts, ctx.errors)


def seed(conn: Any) -> None:
    ensure_state(conn, "dc")
    cur = conn.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
        " values (%s, '26', 'Council Period 26', 'biennium', true) on conflict do nothing",
        (H.JURISDICTION,),
    )
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = '26'",
        (H.JURISDICTION,),
    )
    session_id = cur.fetchone()[0]
    for bill_type, number in (("B", 10), ("B", 20), ("B", 55), ("B", 65), ("B", 66), ("PR", 23)):
        cur.execute(
            "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
            " base_number, identifier, title, stage, content_hash, changed_at)"
            " values (%s, %s, 'dc-council', %s, %s, %s, %s, 'in_committee', '\\x00', now())"
            " on conflict do nothing",
            (
                H.JURISDICTION,
                session_id,
                bill_type,
                number,
                f"{bill_type} {number}",
                f"Title of {bill_type} {number}",
            ),
        )
    for name, key in (
        ("Committee of the Whole", "test/dc/cow"),
        ("Transportation & the Environment", "test/dc/tte"),
        ("Business & Economic Development", "test/dc/bed"),
        ("Judiciary & Public Safety", "test/dc/jps"),
        ("Public Works & Operations", "test/dc/pwo"),
        ("Executive Administration & Labor", "test/dc/eal"),
    ):
        cur.execute(
            "insert into core.committees (jurisdiction_id, chamber_id, name, source_key)"
            " values (%s, 'dc-council', %s, %s) on conflict (source_key) do nothing",
            (H.JURISDICTION, name, key),
        )
    conn.commit()


def hearing(conn: Any, event_id: int) -> tuple[Any, ...]:
    cur = conn.cursor()
    cur.execute(
        "select h.status, h.starts_at, h.chamber_id, h.kind, c.name, h.committee_id is not null,"
        " array(select b.identifier from core.hearing_items i join core.bills b on b.id = i.bill_id"
        "  where i.hearing_id = h.id order by b.identifier)"
        " from core.hearings h left join core.committees c on c.id = h.committee_id"
        " where h.source_key = %s",
        (f"{_COUNCIL}{event_id}",),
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


def test_the_events_parse_committee_time_status_and_bills() -> None:
    meetings = {m.key: m for m in H.parse_events(body("events-live.json"), NOW)[0]}
    public = meetings["54055"]
    assert public.chamber_id == "dc-council"
    assert public.committee_name == "Transportation & the Environment"
    assert public.starts_at.astimezone(EASTERN).strftime("%Y-%m-%d %H:%M") == "2025-03-31 13:00"
    assert public.session_identifier == "26"
    assert public.status == "scheduled"
    assert [i.description for i in public.items] == ["B 65", "B 66"]
    assert meetings["53312"].status == "cancelled"
    assert meetings["53335"].kind == "joint_committee"
    assert meetings["53441"].items[0].description == "PR 23"
    assert meetings["52988"].status == "held"
    assert meetings["52988"].committee_name == "Committee of the Whole"


def test_the_events_url_names_its_window_and_page() -> None:
    assert H.events_url(date(2025, 1, 1), date(2025, 1, 31), 2).endswith(
        "start_date=2025-01-01&end_date=2025-01-31&per_page=50&page=2"
    )


# --- live ----------------------------------------------------------------------------------------


def test_a_live_run_writes_the_hearings_and_tells_ahead_bills(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    result = run(conn, store, routes(NOW), NOW)
    assert result.status == "succeeded", result.errors
    status, starts, chamber, kind, committee, linked, bills = hearing(conn, 54055)
    assert status == "scheduled" and chamber == "dc-council" and kind == "committee"
    assert committee == "Transportation & the Environment" and linked is True
    assert starts.astimezone(EASTERN).strftime("%Y-%m-%d %H:%M") == "2025-03-31 13:00"
    assert bills == ["B 65", "B 66"]
    assert ("B 65", "hearing.scheduled") in events_of(conn, result.run_id)
    assert ("B 66", "hearing.scheduled") in events_of(conn, result.run_id)
    assert hearing(conn, 53312)[0] == "cancelled"
    assert hearing(conn, 52988)[0] == "held"
    assert hearing(conn, 53335)[3] == "joint_committee"


def test_the_same_payload_again_writes_nothing(conn: Any, store: LocalRawStore) -> None:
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
    later = NOW + timedelta(minutes=5)
    result = run(conn, store, routes(later, live=without_live(54055)), later)
    assert result.status == "succeeded", result.errors
    assert hearing(conn, 54055)[0] == "cancelled"
    assert ("B 65", "hearing.changed") in events_of(conn, result.run_id)
    assert hearing(conn, 52988)[0] == "held"  # a past hearing is left alone
    assert hearing(conn, 53335)[0] == "scheduled"


# --- backfill ------------------------------------------------------------------------------------


def test_the_first_live_load_is_a_silent_backfill(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    result = H.run_live(conn, ReplayHttp(routes(NOW)), store, now=NOW)
    assert result is not None and result.status == "succeeded", result and result.errors
    assert result.counts["changed"] > 0
    assert events_of(conn, result.run_id) == []
    assert hearing(conn, 54055)[0] == "scheduled"


def test_the_backfill_is_resumable_and_silent(
    conn: Any, store: LocalRawStore, scratch_db: str
) -> None:
    seed(conn)
    january = {
        H.events_url(date(2025, 1, 1), date(2025, 1, 31), 1): Recorded(
            body("events-2025-01.json"), "application/json"
        )
    }
    february = {
        H.events_url(date(2025, 2, 1), date(2025, 2, 28), 1): Recorded(
            body("events-2025-02.json"), "application/json"
        )
    }
    march = {
        H.events_url(date(2025, 3, 1), date(2025, 3, 31), 1): Recorded(
            body("events-2025-03.json"), "application/json"
        )
    }
    first = B.run(
        conn,
        ReplayHttp(january),
        store,
        now=NOW,
        start=date(2025, 1, 1),
        end=date(2025, 3, 31),
        limit=1,
    )
    assert first.status == "succeeded", first.errors
    assert count(conn, "select count(*) from core.hearings") == 3
    assert load_cursor(conn, B.KEY, H.JURISDICTION).value["next"] == "2025-02-01"
    second = B.run(
        conn,
        ReplayHttp(february),
        store,
        now=NOW,
        start=date(2025, 1, 1),
        end=date(2025, 3, 31),
        limit=1,
    )
    assert second.status == "succeeded", second.errors
    assert load_cursor(conn, B.KEY, H.JURISDICTION).value["next"] == "2025-03-01"
    third = B.run(
        conn,
        ReplayHttp(march),
        store,
        now=NOW,
        start=date(2025, 1, 1),
        end=date(2025, 3, 31),
        limit=1,
    )
    assert third.status == "succeeded", third.errors
    assert load_cursor(conn, B.KEY, H.JURISDICTION).value["next"] == "2025-04-01"
    assert events_of(conn, first.run_id) == []
    assert events_of(conn, second.run_id) == []
    assert events_of(conn, third.run_id) == []
    assert deliveries(scratch_db) == 0
    before = count(conn, "select count(*) from core.hearings")
    again = B.run(
        conn,
        ReplayHttp(march),
        store,
        now=NOW,
        start=date(2025, 1, 1),
        end=date(2025, 3, 31),
    )
    assert_idempotent(conn, again)
    assert count(conn, "select count(*) from core.hearings") == before
