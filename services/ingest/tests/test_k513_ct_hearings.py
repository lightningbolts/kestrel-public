"""K-513 Connecticut committee meetings and hearings reach core.hearings (decision 0563).

The payloads come from tests/fixtures/ct_cga_hearings, recorded once from cga.ct.gov on
2026-12-05: the bulletin list page, and pages 6-17 of the March 4, 2026 Legislative Bulletin
(the committee-meeting and public-hearing sections, trimmed from the 42-page PDF). No test calls
the site (rule 14).

Checked here: the bulletin parses into joint committee meetings and public hearings with the
Eastern time, room, `changed` marker, and agenda bills; a live run writes them and tells each
ahead bill once; the same list twice writes nothing and records no event; the backfill writes no
event and no delivery and resumes through its cursor; a meeting dropped from the bulletin is
marked cancelled, and a past one is left alone.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pg8000.dbapi
import pytest
from fast.kit import Recorded, ReplayHttp, assert_idempotent, count
from kestrel_ingest.adapters.ct_cga import hearings as H
from kestrel_ingest.adapters.ct_cga import hearings_backfill as B
from kestrel_ingest.adapters.ct_cga.parse import CT, SOURCE
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import finish_run, load_cursor, start_run
from wa_wslws.conftest import HOST
from wa_wslws.conftest import conn as _conn
from wa_wslws.conftest import scratch_db as _scratch_db
from wa_wslws.conftest import store as _store

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "ct_cga_hearings"
EASTERN = ZoneInfo("America/New_York")
NOW = datetime(2026, 3, 3, 12, 0, tzinfo=UTC)  # 7:00 AM on March 3 in Hartford
DECEMBER = f"{H.BASE}/2026/bul/pdf/2026BUL01204-R00-BUL.pdf"  # the list page's newest link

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
        H.LIST_URL: Recorded(body("bulletins.html"), "text/html"),
        DECEMBER: Recorded(body("bulletin-2026-03-04.pdf"), "application/pdf"),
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
    run_id = start_run(conn, f"{SOURCE}-hearings", CT, kind)
    ctx = RunContext(conn, ReplayHttp(recorded), store, run_id, kind, now, now.date(), True)
    H.step(ctx, live=live, force=force)
    status = "partial" if ctx.errors else "succeeded"
    finish_run(conn, run_id, status, dict(ctx.counts), ctx.errors)
    return RunResult(run_id, status, ctx.counts, ctx.errors)


def seed(conn: Any) -> None:
    ensure_state(conn, "ct")
    cur = conn.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
        " values (%s, '2026', '2026 Regular Session', 'regular', true)"
        " on conflict (jurisdiction_id, identifier) do nothing",
        (CT,),
    )
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = '2026'", (CT,)
    )
    session_id = cur.fetchone()[0]
    for bill_type, number in (
        ("SB", 7),
        ("SB", 308),
        ("HB", 5390),
        ("SB", 19),
        ("SJ", 37),
    ):
        cur.execute(
            "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
            " base_number, identifier, title, stage, content_hash, changed_at)"
            " values (%s, %s, 'ct-lower', %s, %s, %s, %s, 'in_committee', '\\x00', now())",
            (
                CT,
                session_id,
                bill_type,
                number,
                f"{bill_type} {number}",
                f"Title of {bill_type} {number}",
            ),
        )  # fmt: skip
    for name in (
        "Education",
        "Environment",
        "General Law",
        "Government Administration and Elections",
        "Judiciary",
        "Planning and Development",
        "Public Health",
        "Appropriations",
        "Aging",
        "Children",
        "Labor and Public Employees",
        "Energy and Technology",
    ):
        cur.execute(
            "insert into core.committees (jurisdiction_id, name, source_key) values (%s, %s, %s)",
            (CT, name, f"test-roster/{name}"),
        )
    conn.commit()


def hearing(conn: Any, key: str) -> tuple[Any, ...]:
    cur = conn.cursor()
    cur.execute(
        "select h.status, h.starts_at, h.chamber_id, c.name, h.committee_id is not null, h.kind,"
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


def test_a_bulletin_parses_hearings_and_committee_meetings() -> None:
    meetings = {m.key: m for m in H.parse(body("bulletin-2026-03-04.pdf"))}
    education = meetings["education:20260304:1100"]
    assert education.committee_name == "Education"
    assert education.chamber_id is None
    assert education.kind == "joint_committee"
    assert education.status == "scheduled"
    assert education.starts_at.astimezone(EASTERN).strftime("%Y-%m-%d %H:%M") == "2026-03-04 11:00"
    assert education.location == "Room 1E of the LOB"
    assert education.session_identifier == "2026"
    assert [i.bill.identifier for i in education.items if i.bill][:2] == ["SB 7", "SB 308"]
    assert meetings["aging:20260305:1000"].status == "changed"
    assert meetings["aging:20260305:1000"].committee_name == "Aging"
    assert meetings["general-law:20260304:1000"].location == "Room 1A of the LOB"
    assert [i.bill.identifier for i in meetings["judiciary:20260304:1000"].items if i.bill][:1] == [
        "SB 89"
    ]


# --- live ----------------------------------------------------------------------------------------


def test_a_misspelled_month_still_reads() -> None:
    # Recorded 2026-12-06 from the live February 20, 2026 bulletin (K-572): it prints
    # "TUESDAY, FEBURARY 24, 2026", and the backfill stopped there on every run.
    meetings = {m.key: m for m in H.parse(body("bulletin-2026-02-20.pdf"))}
    labor = meetings["labor-and-public-employees:20260224:1400"]
    assert labor.starts_at.astimezone(EASTERN).strftime("%Y-%m-%d %H:%M") == "2026-02-24 14:00"


def test_a_live_run_writes_the_hearings_and_tells_ahead_bills(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    result = run(conn, store, routes(), NOW)
    assert result.status == "succeeded", result.errors
    status, starts, chamber, committee, linked, kind, bills = hearing(
        conn, "ct-cga:hearing:education:20260304:1100"
    )
    assert status == "scheduled" and chamber is None and linked is True
    assert committee == "Education" and kind == "joint_committee"
    assert starts.astimezone(EASTERN).strftime("%Y-%m-%d %H:%M") == "2026-03-04 11:00"
    assert "SB 7" in bills
    assert ("SB 7", "hearing.scheduled") in events_of(conn, result.run_id)
    assert hearing(conn, "ct-cga:hearing:aging:20260305:1000")[0] == "changed"


def test_the_same_bulletin_again_writes_nothing(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    run(conn, store, routes(), NOW)
    before = count(conn, "select count(*) from core.hearings")
    again = run(conn, store, routes(), NOW + timedelta(minutes=5))
    assert_idempotent(conn, again)
    assert count(conn, "select count(*) from core.hearings") == before


def test_a_meeting_dropped_from_the_bulletin_is_cancelled(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    run(conn, store, routes(), NOW)
    meetings = [
        m for m in H.parse(body("bulletin-2026-03-04.pdf")) if m.key != "aging:20260305:1000"
    ]
    run_id = start_run(conn, f"{SOURCE}-hearings", CT, "live")
    ctx = RunContext(
        conn, ReplayHttp({}), store, run_id, "live", NOW + timedelta(minutes=5), NOW.date(), True
    )
    H._cancel(ctx, meetings, None)
    finish_run(conn, run_id, "succeeded", dict(ctx.counts), ctx.errors)
    assert hearing(conn, "ct-cga:hearing:aging:20260305:1000")[0] == "cancelled"


def test_a_past_meeting_is_left_alone(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    run(conn, store, routes(), NOW)
    meetings = [
        m for m in H.parse(body("bulletin-2026-03-04.pdf")) if m.key != "aging:20260305:1000"
    ]
    after = datetime(2026, 3, 10, 12, 0, tzinfo=UTC)
    run_id = start_run(conn, f"{SOURCE}-hearings", CT, "live")
    ctx = RunContext(conn, ReplayHttp({}), store, run_id, "live", after, after.date(), True)
    H._cancel(ctx, meetings, None)
    finish_run(conn, run_id, "succeeded", dict(ctx.counts), ctx.errors)
    assert hearing(conn, "ct-cga:hearing:aging:20260305:1000")[0] == "changed"


# --- backfill ------------------------------------------------------------------------------------


def test_the_backfill_is_resumable_and_silent(
    conn: Any, store: LocalRawStore, scratch_db: str
) -> None:
    seed(conn)
    clear_hearings(conn)
    day = date(2026, 3, 4)
    next_day = date(2026, 3, 5)
    recorded = {
        H.bulletin_url(day): Recorded(body("bulletin-2026-03-04.pdf"), "application/pdf"),
        H.bulletin_url(next_day): Recorded(b"", "text/html", status=404),
    }
    first = B.run(conn, ReplayHttp(recorded), store, now=NOW, start=day, end=day, limit_days=1)
    assert first.status == "succeeded", first.errors
    assert count(conn, "select count(*) from core.hearings") > 0
    assert load_cursor(conn, B.KEY, CT).value["next"] == next_day.isoformat()
    rest = B.run(conn, ReplayHttp(recorded), store, now=NOW, end=next_day, limit_days=1)
    assert rest.status == "succeeded", rest.errors
    assert load_cursor(conn, B.KEY, CT).value["next"] == "2026-03-06"
    assert events_of(conn, first.run_id) == []
    assert events_of(conn, rest.run_id) == []
    assert deliveries(scratch_db) == 0
    before = count(conn, "select count(*) from core.hearings")
    again = B.run(conn, ReplayHttp(recorded), store, now=NOW, end=next_day)
    assert_idempotent(conn, again)
    assert count(conn, "select count(*) from core.hearings") == before


def test_blocked_list_uses_dated_pdf(conn: Any, store: LocalRawStore) -> None:
    from kestrel_ingest.http import RobotsDisallowed

    class BlockedList(ReplayHttp):
        def get(self, url: str, **kwargs: Any) -> Any:
            if url == H.LIST_URL:
                raise RobotsDisallowed(url)
            return super().get(url, **kwargs)

    seed(conn)
    now = datetime(2026, 3, 4, 12, tzinfo=UTC)
    pdf = H.bulletin_url(now.date())
    http = BlockedList({pdf: Recorded(body("bulletin-2026-03-04.pdf"), "application/pdf")})
    result = H.run_live(conn, http, store, now=now)
    assert result.status == "succeeded", result.errors
    assert result.counts["hearings_seen"] > 0


def test_blocked_list_and_unpublished_pdf_leave_the_cursor(conn: Any, store: LocalRawStore) -> None:
    from kestrel_ingest.http import Response, RobotsDisallowed

    class Unpublished(ReplayHttp):
        def get(self, url: str, **kwargs: Any) -> Any:
            if url == H.LIST_URL:
                raise RobotsDisallowed(url)
            return Response(url, 404, "text/html", b"")

    seed(conn)
    now = datetime(2026, 3, 4, 12, tzinfo=UTC)
    result = H.run_live(conn, Unpublished({}), store, now=now)
    assert result.status == "succeeded", result.errors
    assert "latest" not in dict(load_cursor(conn, H.KEY, CT).value)
