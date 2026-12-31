"""K-511 Minnesota committee meetings reach core.hearings (decision 0561).

Every payload comes from tests/fixtures/mn_legislature_hearings, recorded once from
mnsenate.gov and house.mn.gov on 2026-12-05; no test calls the site (rule 14). The Senate day is
trimmed to drop a meeting, as a before-and-after pair.

Checked here: a Senate day parses into its committee, Central start time, status and agenda
bills; the House's currently posted page parses (its only committee cards are live, so this
recording has none); a live run writes the meetings and tells each stored ahead bill once; the
same day twice writes nothing and records no event; the backfill writes no event and no
delivery and resumes through its cursor; a meeting dropped from the upcoming list is marked
cancelled, and a past one is left alone.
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
from kestrel_ingest.adapters.mn_legislature import hearings as H
from kestrel_ingest.adapters.mn_legislature import hearings_backfill as B
from kestrel_ingest.adapters.mn_legislature.live import MN
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import finish_run, start_run
from wa_wslws.conftest import HOST
from wa_wslws.conftest import conn as _conn
from wa_wslws.conftest import scratch_db as _scratch_db
from wa_wslws.conftest import store as _store

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "mn_legislature_hearings"
CENTRAL = ZoneInfo("America/Chicago")
NOW = datetime(2025, 4, 9, 0, 0, tzinfo=UTC)  # 7:00 PM on April 8 in Saint Paul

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


def day(*, drop: int | None = None) -> bytes:
    data = json.loads(body("senate-daily-2025-04-09.json"))
    if drop is not None:
        data["events"] = [e for e in data["events"] if e.get("hearing_id") != drop]
    return json.dumps(data).encode()


def routes(*, drop: int | None = None) -> dict[str, Recorded]:
    return {
        f"{H.SENATE}/upcoming": Recorded(day(drop=drop), "application/json"),
        H.HOUSE: Recorded(body("house-all.html"), "text/html"),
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
    run_id = start_run(conn, f"{H.SOURCE}-hearings", MN, kind)
    ctx = RunContext(conn, ReplayHttp(recorded), store, run_id, kind, now, now.date(), True)
    H.step(ctx, live=live, force=force)
    status = "partial" if ctx.errors else "succeeded"
    finish_run(conn, run_id, status, dict(ctx.counts), ctx.errors)
    return RunResult(run_id, status, ctx.counts, ctx.errors)


def seed(conn: Any) -> None:
    H.ensure_session(conn, "2025-2026")
    cur = conn.cursor()
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = '2025-2026'",
        (MN,),
    )
    session_id = cur.fetchone()[0]
    for number in (1098, 1417, 2255):
        cur.execute(
            "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
            " base_number, identifier, title, stage, content_hash, changed_at)"
            " values (%s, %s, 'mn-upper', 'SF', %s, %s, %s, 'in_committee', '\\x00', now())",
            (MN, session_id, number, f"SF {number}", f"Title of SF {number}"),
        )  # fmt: skip
    # The committee comes from the rosters in production; the meeting links to it by name.
    for chamber in ("mn-lower", "mn-upper"):
        conn.cursor().execute(
            "insert into core.committees (jurisdiction_id, chamber_id, name, source_key)"
            " values (%s, %s, %s, %s)",
            (MN, chamber, "Judiciary and Public Safety", f"test-roster/{chamber}"),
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


def test_a_senate_day_parses_status_and_bills() -> None:
    meetings = {m.key: m for m in H.parse_senate(body("senate-daily-2025-04-09.json"))}
    meeting = meetings["19281"]
    assert meeting.chamber_id == "mn-upper"
    assert meeting.committee_name == "Judiciary and Public Safety"
    assert meeting.status == "scheduled"
    assert meeting.starts_at.astimezone(CENTRAL).strftime("%Y-%m-%d %H:%M") == "2025-04-09 12:30"
    assert meeting.location == "G-15, Capitol"
    assert [i.bill.identifier for i in meeting.items] == ["SF 1098"]
    changed = {m.key: m for m in H.parse_senate(body("senate-daily-2025-04-11.json"))}["19367"]
    assert changed.status == "changed"
    assert sorted(i.bill.identifier for i in changed.items) == ["SF 1098", "SF 1417"]
    # The House page's only cards in this recording are commissions, not committees.
    assert H.parse_house(body("house-all.html")) == []


# --- live ----------------------------------------------------------------------------------------


def test_a_live_run_writes_the_hearings_and_tells_ahead_bills(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    result = run(conn, store, routes(), NOW)
    assert result.status == "succeeded", result.errors
    status, starts, chamber, committee, linked, bills = hearing(conn, "mn-legislature:senate:19281")
    assert status == "scheduled" and chamber == "mn-upper" and linked is True
    assert committee == "Judiciary and Public Safety"
    assert starts.astimezone(CENTRAL).strftime("%Y-%m-%d %H:%M") == "2025-04-09 12:30"
    assert bills == ["SF 1098"]
    assert ("SF 1098", "hearing.scheduled") in events_of(conn, result.run_id)


def test_the_same_day_again_writes_nothing(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    run(conn, store, routes(), NOW)
    before = count(conn, "select count(*) from core.hearings")
    again = run(conn, store, routes(), NOW + timedelta(minutes=5), force=True)
    assert_idempotent(conn, again)
    assert count(conn, "select count(*) from core.hearings") == before


def test_a_meeting_dropped_from_the_upcoming_list_is_cancelled(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    run(conn, store, routes(), NOW)
    result = run(conn, store, routes(drop=19281), NOW + timedelta(minutes=5))
    assert result.status == "succeeded", result.errors
    assert hearing(conn, "mn-legislature:senate:19281")[0] == "cancelled"


def test_a_past_meeting_is_left_alone(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    after = datetime(2025, 4, 9, 20, 0, tzinfo=UTC)  # 3:00 PM in Saint Paul
    run(conn, store, routes(), after)
    result = run(conn, store, routes(drop=19281), after + timedelta(minutes=5))
    assert result.status == "succeeded", result.errors
    assert hearing(conn, "mn-legislature:senate:19281")[0] == "scheduled"


# --- backfill ------------------------------------------------------------------------------------


def test_the_backfill_is_resumable_and_silent(
    conn: Any, store: LocalRawStore, scratch_db: str
) -> None:
    seed(conn)
    clear_hearings(conn)
    routes_ = {
        H.dates_url(): Recorded(body("senate-alldates.json"), "application/json"),
        H.daily_url(date(2025, 4, 9)): Recorded(
            body("senate-daily-2025-04-09.json"), "application/json"
        ),
        H.daily_url(date(2025, 4, 10)): Recorded(
            body("senate-daily-2025-04-10.json"), "application/json"
        ),
        H.daily_url(date(2025, 4, 11)): Recorded(
            body("senate-daily-2025-04-11.json"), "application/json"
        ),
        H.HOUSE: Recorded(body("house-all.html"), "text/html"),
    }
    first = B.run(
        conn,
        ReplayHttp(routes_),
        store,
        now=NOW,
        start=date(2025, 4, 9),
        end=date(2025, 4, 11),
        limit_days=1,
    )
    assert first.status == "succeeded", first.errors
    first_count = count(conn, "select count(*) from core.hearings")
    assert first_count > 0
    rest = B.run(
        conn,
        ReplayHttp(routes_),
        store,
        now=NOW,
        end=date(2025, 4, 11),
    )
    assert rest.status == "succeeded", rest.errors
    assert count(conn, "select count(*) from core.hearings") > first_count
    assert events_of(conn, first.run_id) == []
    assert events_of(conn, rest.run_id) == []
    assert deliveries(scratch_db) == 0
    before = count(conn, "select count(*) from core.hearings")
    again = B.run(conn, ReplayHttp(routes_), store, now=NOW, end=date(2025, 4, 11))
    assert_idempotent(conn, again)
    assert count(conn, "select count(*) from core.hearings") == before
