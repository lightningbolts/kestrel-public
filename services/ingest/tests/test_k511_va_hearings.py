"""K-511 Virginia committee meetings reach core.hearings (decision 0561).

Every payload comes from tests/fixtures/va_lis_hearings, recorded once from lis.virginia.gov on
2026-12-05; no test calls the site (rule 14). The recorded schedule window is trimmed here to
the meetings a case needs, as a before-and-after pair.

Checked here: a schedule parses into its chamber, committee, Eastern start time, status and
agenda numbers; a docket's bills become the hearing's items; a live run writes the meetings and
tells each stored agenda bill once; the same payloads twice write nothing and record no event;
the backfill writes no event and no delivery and resumes through its cursor; a meeting dropped
from the window is marked cancelled, and a past one is left alone.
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
from kestrel_ingest.adapters.va_lis import hearings as H
from kestrel_ingest.adapters.va_lis import hearings_backfill as B
from kestrel_ingest.adapters.va_lis.live import ensure_session
from kestrel_ingest.adapters.va_lis.parse import VA
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import finish_run, start_run
from wa_wslws.conftest import HOST
from wa_wslws.conftest import conn as _conn
from wa_wslws.conftest import scratch_db as _scratch_db
from wa_wslws.conftest import store as _store

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "va_lis_hearings"
EASTERN = ZoneInfo("America/New_York")
NOW = datetime(2025, 1, 31, 0, 0, tzinfo=UTC)  # 7:00 PM on January 30 in Richmond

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


def window(start: str, end: str) -> tuple[str, bytes]:
    name = "schedules-2025-01-30.json" if start == "2025-01-30" else "schedules-2025-02-05.json"
    return H.schedules_url(date.fromisoformat(start), date.fromisoformat(end)), body(name)


def routes(
    start: str = "2025-01-30", end: str = "2025-02-04", *, drop: set[int] | None = None
) -> dict[str, Recorded]:
    url, raw = window(start, end)
    if drop:
        data = json.loads(raw)
        data["Schedules"] = [r for r in data["Schedules"] if r["ScheduleID"] not in drop]
        raw = json.dumps(data).encode()
    out = {url: Recorded(raw, "application/json")}
    meetings, dockets = H.parse_schedules(raw)
    for docket_id in dockets.values():
        out[H.dockets_url(docket_id)] = Recorded(
            body(f"docket-{docket_id}.json"), "application/json"
        )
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
    run_id = start_run(conn, f"{H.SOURCE}-hearings", VA, kind)
    ctx = RunContext(conn, ReplayHttp(recorded), store, run_id, kind, now, now.date(), True)
    H.step(
        ctx,
        live=live,
        force=force,
        start=date(2025, 1, 30),
        end=date(2025, 2, 4),
    )
    status = "partial" if ctx.errors else "succeeded"
    finish_run(conn, run_id, status, dict(ctx.counts), ctx.errors)
    return RunResult(run_id, status, ctx.counts, ctx.errors)


def seed(conn: Any) -> None:
    ensure_session(conn, "20251")
    cur = conn.cursor()
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = '2025'", (VA,)
    )
    session_id = cur.fetchone()[0]
    for number in (750, 772, 775, 800, 739):
        cur.execute(
            "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
            " base_number, identifier, title, stage, content_hash, changed_at)"
            " values (%s, %s, 'va-upper', 'SB', %s, %s, %s, 'in_committee', '\\x00', now())",
            (VA, session_id, number, f"SB {number}", f"Title of SB {number}"),
        )  # fmt: skip
    # The committee comes from the rosters in production; the meeting links to it by name.
    for chamber in ("va-lower", "va-upper"):
        conn.cursor().execute(
            "insert into core.committees (jurisdiction_id, chamber_id, name, source_key)"
            " values (%s, %s, %s, %s)",
            (VA, chamber, "Courts of Justice", f"test-roster/{chamber}"),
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


def test_a_schedule_and_its_docket_parse_with_status_and_bills() -> None:
    meetings, dockets = H.parse_schedules(body("schedules-2025-01-30.json"))
    by_id = {m.schedule_id: m for m in meetings}
    cancelled = by_id[714]
    assert cancelled.chamber_id == "va-upper"
    assert cancelled.status == "cancelled"
    changed = by_id[1316]
    assert changed.status == "changed"
    assert changed.chamber_id == "va-upper"
    docket = H.parse_docket(body("docket-20741.json"), changed)
    assert docket.starts_at.astimezone(EASTERN).strftime("%Y-%m-%d %H:%M") == "2025-02-03 08:00"
    assert docket.committee_name == "Courts of Justice"
    assert docket.session_identifier == "2025"
    assert "SB 775" in [i.bill.identifier for i in docket.items if i.bill]
    committee = by_id[1033]
    assert committee.chamber_id == "va-lower"
    assert committee.starts_at.astimezone(EASTERN).strftime("%Y-%m-%d %H:%M") == "2025-01-30 07:30"
    assert 20741 in dockets.values()


# --- live ----------------------------------------------------------------------------------------


def test_a_live_run_writes_the_hearings_and_tells_ahead_bills(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    result = run(conn, store, routes(), NOW)
    assert result.status == "succeeded", result.errors
    status, starts, chamber, committee, linked, bills = hearing(conn, "va-lis:schedule:1316")
    assert status == "changed" and chamber == "va-upper" and linked is True
    assert committee == "Courts of Justice"
    assert starts.astimezone(EASTERN).strftime("%Y-%m-%d %H:%M") == "2025-02-03 08:00"
    assert "SB 775" in bills and "SB 750" in bills
    # The January 30 meetings are history: no event. February bills are told once.
    events = run_events(conn, result.run_id)
    assert ("SB 739", "hearing.scheduled") not in events
    assert ("SB 800", "hearing.scheduled") in events


def test_the_same_payloads_again_write_nothing(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    run(conn, store, routes(), NOW)
    before = count(conn, "select count(*) from core.hearings")
    again = run(conn, store, routes(), NOW + timedelta(minutes=5), force=True)
    assert_idempotent(conn, again)
    assert count(conn, "select count(*) from core.hearings") == before


def test_a_meeting_dropped_from_the_window_is_cancelled_and_a_past_one_is_left(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    run(conn, store, routes(), NOW)
    result = run(conn, store, routes(drop={1337}), NOW + timedelta(minutes=5))
    assert result.status == "succeeded", result.errors
    assert hearing(conn, "va-lis:schedule:1337")[0] == "cancelled"
    assert hearing(conn, "va-lis:schedule:1301")[0] == "scheduled"


# --- backfill ------------------------------------------------------------------------------------


def test_the_backfill_is_resumable_and_silent(
    conn: Any, store: LocalRawStore, scratch_db: str
) -> None:
    seed(conn)
    clear_hearings(conn)
    routes_ = routes()
    second_url, second_raw = window("2025-02-05", "2025-02-07")
    routes_[second_url] = Recorded(second_raw, "application/json")
    for docket_id in H.parse_schedules(second_raw)[1].values():
        routes_[H.dockets_url(docket_id)] = Recorded(
            body(f"docket-{docket_id}.json"), "application/json"
        )
    first = B.run(
        conn,
        ReplayHttp(routes_),
        store,
        now=NOW,
        start=date(2025, 1, 30),
        end=date(2025, 2, 7),
        window=6,
        limit_windows=1,
    )
    assert first.status == "succeeded", first.errors
    first_count = count(conn, "select count(*) from core.hearings")
    assert first_count > 0
    rest = B.run(
        conn,
        ReplayHttp(routes_),
        store,
        now=NOW,
        end=date(2025, 2, 7),
        window=6,
    )
    assert count(conn, "select count(*) from core.hearings") > first_count
    assert run_events(conn, first.run_id) == []
    assert run_events(conn, rest.run_id) == []
    assert deliveries(scratch_db) == 0
    before = count(conn, "select count(*) from core.hearings")
    again = B.run(conn, ReplayHttp(routes_), store, now=NOW, end=date(2025, 2, 7), window=6)
    assert_idempotent(conn, again)
    assert count(conn, "select count(*) from core.hearings") == before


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


def run_events(conn: Any, run_id: int) -> list[tuple[str, str]]:
    return events_of(conn, run_id)
