"""K-513 Oklahoma House committee meetings reach core.hearings (decision 0563).

Every event comes from tests/fixtures/ok_okhouse_hearings/events-2026.json, recorded once from
the House calendar API on 2026-12-05; no test calls the site (rule 14). The recording holds seven
real events: a cancelled meeting, oversight and standing committees, one with a single bill, one
with no bill, and the March meetings used as upcoming in the live tests.

Checked here: a page parses into meetings with the committee, Central time, status, agenda bills
and notice link; a live run writes the meetings and tells each stored ahead bill once; the same
page twice writes nothing and records no event; the backfill writes no event and no delivery and
resumes through its cursor; a meeting dropped from the upcoming window is marked cancelled, and a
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
from fast.kit import assert_idempotent, count
from kestrel_ingest.adapters.ok_okhouse import hearings as H
from kestrel_ingest.adapters.ok_okhouse import hearings_backfill as B
from kestrel_ingest.adapters.ok_okhouse.hearings import OK
from kestrel_ingest.adapters.ok_okhouse.parse import SOURCE
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.http import Response
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import finish_run, load_cursor, start_run
from wa_wslws.conftest import HOST
from wa_wslws.conftest import conn as _conn
from wa_wslws.conftest import scratch_db as _scratch_db
from wa_wslws.conftest import store as _store

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "ok_okhouse_hearings"
CENTRAL = ZoneInfo("America/Chicago")
NOW = datetime(2026, 3, 10, 12, 0, tzinfo=UTC)  # 7:00 AM on March 10 in Oklahoma City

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


def events() -> list[dict[str, Any]]:
    return json.loads((FIXTURES / "events-2026.json").read_bytes())["events"]["data"]


def body() -> bytes:
    return (FIXTURES / "events-2026.json").read_bytes()


class Api:
    """The recorded events, filtered and paged as the House API answers a POST."""

    def __init__(self, rows: list[dict[str, Any]] | None = None, page: int = 500) -> None:
        self.rows = events() if rows is None else rows
        self.page = page
        self.calls: list[dict[str, Any]] = []

    def post(self, url: str, payload: bytes, content_type: str, **_: Any) -> Response:
        assert url == H.API
        assert content_type == "text/plain"
        asked = json.loads(payload)
        self.calls.append(asked)
        start, end = asked["start"], asked["end"]
        rows = [r for r in self.rows if start <= r["attributes"]["startDatetime"] < end]
        offset = int(asked.get("offset") or 0)
        limit = min(int(asked.get("limit") or 500), self.page)
        page = rows[offset : offset + limit]
        answer = {
            "events": {
                "data": page,
                "meta": {"pagination": {"total": len(rows)}},
            }
        }
        return Response(url, 200, "application/json", json.dumps(answer).encode())

    def get(self, url: str, **_: Any) -> Response:
        raise AssertionError(f"no GET expected: {url}")


def without(custom_id: str) -> list[dict[str, Any]]:
    return [e for e in events() if e["attributes"].get("customId") != custom_id]


def run(
    conn: Any,
    store: LocalRawStore,
    api: Api,
    now: datetime,
    *,
    live: bool = True,
    force: bool = False,
) -> RunResult:
    kind = "live" if live else "backfill"
    run_id = start_run(conn, f"{SOURCE}-hearings", OK, kind)
    ctx = RunContext(conn, api, store, run_id, kind, now, now.date(), True)
    H.step(ctx, live=live, force=force)
    status = "partial" if ctx.errors else "succeeded"
    finish_run(conn, run_id, status, dict(ctx.counts), ctx.errors)
    return RunResult(run_id, status, ctx.counts, ctx.errors)


def seed(conn: Any) -> None:
    ensure_state(conn, "ok")
    cur = conn.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
        " values (%s, '2025-2026', '2025-2026 Legislature', 'biennium', true)"
        " on conflict (jurisdiction_id, identifier) do nothing",
        (OK,),
    )
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = '2025-2026'",
        (OK,),
    )
    session_id = cur.fetchone()[0]
    for bill_type, number in (("HB", 3329), ("HB", 2987), ("SB", 1873)):
        cur.execute(
            "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
            " base_number, identifier, title, stage, content_hash, changed_at)"
            " values (%s, %s, %s, %s, %s, %s, %s, 'in_committee', '\\x00', now())",
            (
                OK,
                session_id,
                "ok-lower",
                bill_type,
                number,
                f"{bill_type} {number}",
                f"Title of {bill_type} {number}",
            ),
        )  # fmt: skip
    for name in ("Rules", "Agriculture", "Education Oversight", "Business"):
        cur.execute(
            "insert into core.committees (jurisdiction_id, chamber_id, name, source_key)"
            " values (%s, 'ok-lower', %s, %s)",
            (OK, name, f"test-roster/{name}"),
        )
    conn.commit()


def hearing(conn: Any, key: str) -> tuple[Any, ...]:
    cur = conn.cursor()
    cur.execute(
        "select h.status, h.starts_at, h.chamber_id, c.name, h.committee_id is not null,"
        " h.agenda_url,"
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


def test_a_page_parses_meetings_time_status_bills_and_link() -> None:
    meetings = {m.key: m for m in H.parse(body())}
    rules = meetings["RULES-20260324-09150000"]
    assert rules.chamber_id == "ok-lower"
    assert rules.committee_name == "Rules"
    assert rules.status == "scheduled"
    assert rules.session_identifier == "2025-2026"
    assert rules.starts_at.astimezone(CENTRAL).strftime("%Y-%m-%d %H:%M") == "2026-03-24 09:15"
    assert rules.location == "ROOM 450"
    assert [i.bill.identifier for i in rules.items if i.bill] == ["HB 3329"]
    assert rules.agenda_url is not None and rules.agenda_url.endswith(
        "CMN-RULES-20260324-09150000.pdf"
    )
    assert meetings["AGRI-20260202-15000000"].status == "cancelled"
    assert [i.bill.identifier for i in meetings["RULES-20260303-13300000"].items if i.bill][:2] == [
        "HB 3015",
        "HB 3114",
    ]


# --- live ----------------------------------------------------------------------------------------


def test_a_live_run_writes_the_meetings_and_tells_ahead_bills(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    result = run(conn, store, Api(), NOW, force=True)
    assert result.status == "succeeded", result.errors
    status, starts, chamber, committee, linked, agenda_url, bills = hearing(
        conn, "ok-okhouse:hearing:RULES-20260324-09150000"
    )
    assert status == "scheduled" and chamber == "ok-lower" and linked is True
    assert committee == "Rules"
    assert starts.astimezone(CENTRAL).strftime("%Y-%m-%d %H:%M") == "2026-03-24 09:15"
    assert agenda_url.endswith("CMN-RULES-20260324-09150000.pdf")
    assert bills == ["HB 3329"]
    assert ("HB 3329", "hearing.scheduled") in events_of(conn, result.run_id)


def test_the_same_page_again_writes_nothing(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    run(conn, store, Api(), NOW, force=True)
    before = count(conn, "select count(*) from core.hearings")
    again = run(conn, store, Api(), NOW + timedelta(minutes=16))
    assert_idempotent(conn, again)
    assert count(conn, "select count(*) from core.hearings") == before


def test_a_meeting_dropped_from_the_upcoming_window_is_cancelled(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    run(conn, store, Api(), NOW, force=True)
    later = NOW + timedelta(minutes=16)
    result = run(conn, store, Api(without("RULES-20260324-09150000")), later, force=True)
    assert result.status == "succeeded", result.errors
    assert hearing(conn, "ok-okhouse:hearing:RULES-20260324-09150000")[0] == "cancelled"


def test_a_past_meeting_is_left_alone(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    run(conn, store, Api(), NOW, force=True)
    after = datetime(2026, 4, 1, 12, 0, tzinfo=UTC)
    result = run(
        conn,
        store,
        Api(without("RULES-20260324-09150000")),
        after,
        force=True,
    )
    assert result.status == "succeeded", result.errors
    assert hearing(conn, "ok-okhouse:hearing:RULES-20260324-09150000")[0] == "scheduled"


# --- backfill ------------------------------------------------------------------------------------


def test_the_backfill_is_resumable_and_silent(
    conn: Any, store: LocalRawStore, scratch_db: str
) -> None:
    seed(conn)
    clear_hearings(conn)
    first = B.run(
        conn,
        Api(page=2),
        store,
        now=NOW,
        start=date(2026, 2, 1),
        end=date(2026, 3, 31),
        limit_months=1,
    )
    assert first.status == "succeeded", first.errors
    assert count(conn, "select count(*) from core.hearings") > 0
    assert load_cursor(conn, B.KEY, OK).value["next"] == "2026-03-01"
    rest = B.run(conn, Api(page=2), store, now=NOW, end=date(2026, 3, 31), limit_months=1)
    assert rest.status == "succeeded", rest.errors
    assert load_cursor(conn, B.KEY, OK).value["next"] == "2026-04-01"
    assert events_of(conn, first.run_id) == []
    assert events_of(conn, rest.run_id) == []
    assert deliveries(scratch_db) == 0
    before = count(conn, "select count(*) from core.hearings")
    again = B.run(conn, Api(page=2), store, now=NOW, end=date(2026, 3, 31))
    assert_idempotent(conn, again)
    assert count(conn, "select count(*) from core.hearings") == before
