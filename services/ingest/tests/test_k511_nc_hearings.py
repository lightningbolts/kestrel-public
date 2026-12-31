"""K-511 North Carolina committee meetings reach core.hearings (decision 0561).

Every page comes from tests/fixtures/nc_ncleg_hearings, recorded once from ncleg.gov on
2026-12-05; no test calls the site (rule 14). The February 2025 page is trimmed to the meetings
a case needs, as a before-and-after pair; its rows are the real ones.

Checked here: a meeting row parses into its chamber, committee, Eastern start time, status
(held, cancelled, changed) and agenda numbers, which resolve to the stored bill's real type; a
live run writes the meetings and tells each stored agenda bill once; the same page twice writes
nothing and records no event; the backfill writes no event and no delivery and resumes through
its cursor; a meeting dropped from the calendar is marked cancelled, and a past one is left
alone.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pg8000.dbapi
import pytest
from fast.kit import Recorded, ReplayHttp, assert_idempotent, count, run_events
from kestrel_ingest.adapters.nc_ncleg import hearings as H
from kestrel_ingest.adapters.nc_ncleg import hearings_backfill as B
from kestrel_ingest.adapters.nc_ncleg.live import ensure_nc
from kestrel_ingest.adapters.nc_ncleg.parse import NC
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import finish_run, start_run
from wa_wslws.conftest import HOST
from wa_wslws.conftest import conn as _conn
from wa_wslws.conftest import scratch_db as _scratch_db
from wa_wslws.conftest import store as _store

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "nc_ncleg_hearings"
EASTERN = ZoneInfo("America/New_York")
NOW = datetime(2025, 2, 10, 12, 0, tzinfo=UTC)  # 7:00 AM in Raleigh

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


def calendar_with(*notices: int) -> bytes:
    """The recorded February page cut down to these meeting notices."""
    text = body("calendar-2025-02.html").decode()
    out = ["<html><head><title>Legislative Calendar</title></head><body>"]
    for group in H._GROUP.split(text)[1:]:
        line = H._DATE_LINE.search(group)
        if line is None:
            continue
        blocks = [
            b for b in H._BLOCK.findall(group) if any(f"/NoticeDocument/{n}/" in b for n in notices)
        ]
        if blocks:
            out.append('<div class="row cal-event-day">')
            out.append(line[0])
            for block in blocks:
                out.append('<div class="cal-event row">')
                out.append(block)
                out.append("</div>")
            out.append("</div>")
    out.append("</body></html>")
    return "".join(out).encode()


def routes(notices: tuple[int, ...] = (6949, 6970)) -> dict[str, Recorded]:
    return {H.CURRENT_URL: Recorded(calendar_with(*notices), "text/html")}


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
    run_id = start_run(conn, f"{H.SOURCE}-hearings", NC, kind)
    ctx = RunContext(conn, ReplayHttp(recorded), store, run_id, kind, now, now.date(), True)
    H.step(ctx, live=live, force=force)
    status = "partial" if ctx.errors else "succeeded"
    finish_run(conn, run_id, status, dict(ctx.counts), ctx.errors)
    return RunResult(run_id, status, ctx.counts, ctx.errors)


def seed(conn: Any) -> None:
    ensure_nc(conn, 2025)
    cur = conn.cursor()
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = '2025'", (NC,)
    )
    session_id = cur.fetchone()[0]
    bills = [("SB", 13, "nc-upper"), ("SB", 24, "nc-upper"), ("SB", 37, "nc-upper"),
             ("HB", 48, "nc-lower")]  # fmt: skip
    for btype, number, chamber in bills:
        cur.execute(
            "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
            " base_number, identifier, title, stage, content_hash, changed_at)"
            " values (%s, %s, %s, %s, %s, %s, %s, 'in_committee', '\\x00', now())",
            (NC, session_id, chamber, btype, number, f"{btype} {number}",
             f"Title of {btype} {number}"),
        )  # fmt: skip
    # The committee comes from the rosters in production; the meeting links to it by name.
    for chamber in ("nc-lower", "nc-upper"):
        conn.cursor().execute(
            "insert into core.committees (jurisdiction_id, chamber_id, name, source_key)"
            " values (%s, %s, %s, %s)",
            (NC, chamber, "Commerce and Insurance", f"test-roster/{chamber}"),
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


def events_for(conn: Any, run_id: int, key: str) -> list[tuple[str, str]]:
    cur = conn.cursor()
    cur.execute(
        "select b.bill_type || ' ' || b.base_number, e.type from core.bill_events e"
        " join core.bills b on b.id = e.bill_id"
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


def test_a_calendar_parses_meetings_with_their_status_and_bills() -> None:
    found = {m.key: m for m in H.parse_calendar(body("calendar-2025-02.html"))}
    held = found["6949"]
    assert held.chamber_id == "nc-upper"
    assert held.committee_name == "Commerce and Insurance"
    assert held.status == "held"
    assert held.starts_at.astimezone(EASTERN).strftime("%Y-%m-%d %H:%M") == "2025-02-04 13:00"
    assert held.location == "544 LOB"
    assert [(i.bill.letter, i.bill.base_number) for i in held.items] == [("S", 37), ("S", 13)]
    assert found["6985"].status == "cancelled"
    assert found["6985"].committee_name == "Appropriations, Capital and Information Technology"
    january = H.parse_calendar(body("calendar-2025-01.html"))
    assert [m.key for m in january] == ["6942"]


# --- live ----------------------------------------------------------------------------------------


def test_a_live_run_writes_the_hearings_and_resolves_bill_types(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    result = run(conn, store, routes((6949, 6970, 6972)), NOW)
    assert result.status == "succeeded", result.errors
    _status, starts, chamber, committee, linked, bills = hearing(conn, "nc-ncleg:calendar:6949")
    assert _status == "held" and chamber == "nc-upper" and linked is True
    assert committee == "Commerce and Insurance"
    assert starts.astimezone(EASTERN).strftime("%Y-%m-%d %H:%M") == "2025-02-04 13:00"
    assert bills == ["SB 13", "SB 37"]
    # A past meeting read for the first time in a live run is history: no event for it.
    assert events_for(conn, result.run_id, "nc-ncleg:calendar:6949") == []
    # The upcoming meetings do tell their bills once.
    assert ("SB 24", "hearing.scheduled") in events_for(
        conn, result.run_id, "nc-ncleg:calendar:6970"
    )
    # 6972 starts after the run's clock: the source says it ended, and it is still ahead.
    assert hearing(conn, "nc-ncleg:calendar:6972")[0] == "held"


def test_the_same_page_again_writes_nothing(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    run(conn, store, routes((6949, 6970, 6972)), NOW)
    before = count(conn, "select count(*) from core.hearings")
    again = run(conn, store, routes((6949, 6970, 6972)), NOW + timedelta(minutes=5), force=True)
    assert_idempotent(conn, again)
    assert count(conn, "select count(*) from core.hearings") == before


def test_a_meeting_dropped_from_the_calendar_is_cancelled_and_a_past_one_is_left(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    run(conn, store, routes((6949, 6970, 6972)), NOW)
    result = run(conn, store, routes((6949, 6970)), NOW + timedelta(minutes=5))
    assert result.status == "succeeded", result.errors
    assert hearing(conn, "nc-ncleg:calendar:6972")[0] == "cancelled"
    assert hearing(conn, "nc-ncleg:calendar:6949")[0] == "held"


# --- backfill ------------------------------------------------------------------------------------


def test_the_backfill_is_resumable_and_silent(
    conn: Any, store: LocalRawStore, scratch_db: str
) -> None:
    seed(conn)
    clear_hearings(conn)
    # The backfill reads a page per month; the two recorded months stand in for the series.
    routes_ = {
        H.month_url(1, 2025): Recorded(body("calendar-2025-01.html"), "text/html"),
        H.month_url(2, 2025): Recorded(body("calendar-2025-02.html"), "text/html"),
    }
    first = B.run(
        conn,
        ReplayHttp(routes_),
        store,
        now=NOW,
        limit_months=1,
        start=(2025, 1),
        end=(2025, 2),
    )
    assert first.status == "succeeded", first.errors
    assert count(conn, "select count(*) from core.hearings") == 1
    rest = B.run(conn, ReplayHttp(routes_), store, now=NOW, end=(2025, 2))
    assert count(conn, "select count(*) from core.hearings") == 97
    assert run_events(conn, first.run_id) == []
    assert run_events(conn, rest.run_id) == []
    assert deliveries(scratch_db) == 0
    before = count(conn, "select count(*) from core.hearings")
    again = B.run(conn, ReplayHttp(routes_), store, now=NOW, end=(2025, 2))
    assert_idempotent(conn, again)
    assert count(conn, "select count(*) from core.hearings") == before
