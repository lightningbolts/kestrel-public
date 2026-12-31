"""K-513 Iowa committee meetings reach core.hearings (decision 0563).

Every payload comes from tests/fixtures/ia_legis_hearings, recorded once from
legis.iowa.gov/committees/meetings on 2026-12-05; no test calls the site (rule 14). The 2025
fixture is the real list trimmed to ten House and six Senate rows: a cancelled meeting, past
meetings, upcoming ones, a subcommittee, and one the agenda says was rescheduled.

Checked here: a list window parses into its committee, Central start time, status and agenda
bills; a live run writes the meetings and tells each stored ahead bill once; the same window
twice writes nothing and records no event; the backfill writes no event and no delivery and
resumes through its cursor; a meeting dropped from the upcoming window is marked cancelled, and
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
from kestrel_ingest.adapters.ia_legis import hearings as H
from kestrel_ingest.adapters.ia_legis import hearings_backfill as B
from kestrel_ingest.adapters.ia_legis.parse import IA, SOURCE
from kestrel_ingest.adapters.ia_legis.reference import ensure_ia
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import finish_run, load_cursor, start_run
from wa_wslws.conftest import HOST
from wa_wslws.conftest import conn as _conn
from wa_wslws.conftest import scratch_db as _scratch_db
from wa_wslws.conftest import store as _store

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "ia_legis_hearings"
CENTRAL = ZoneInfo("America/Chicago")
NOW = datetime(2025, 1, 21, 12, 0, tzinfo=UTC)  # 6:00 AM on January 21 in Des Moines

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


def routes(now: datetime, *, house: bytes | None = None) -> dict[str, Recorded]:
    start = now.astimezone(CENTRAL).date()
    end = start + timedelta(days=H.LIVE_DAYS)
    return {
        H.list_url("H", start, end): Recorded(house or body("house-2025.html"), "text/html"),
        H.list_url("S", start, end): Recorded(body("senate-2025.html"), "text/html"),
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
    run_id = start_run(conn, f"{SOURCE}-hearings", IA, kind)
    ctx = RunContext(conn, ReplayHttp(recorded), store, run_id, kind, now, now.date(), True)
    H.step(ctx, live=live)
    status = "partial" if ctx.errors else "succeeded"
    finish_run(conn, run_id, status, dict(ctx.counts), ctx.errors)
    return RunResult(run_id, status, ctx.counts, ctx.errors)


def without(name: str, key: str) -> bytes:
    text = body(name).decode()
    for found in H._ROW.finditer(text):
        meeting = H._meeting("H", found[1], found[2], found[3] or "")
        if meeting is not None and meeting.key == key:
            return (text[: found.start()] + text[found.end() :]).encode()
    raise AssertionError(f"no meeting {key} in {name}")


def seed(conn: Any) -> None:
    ensure_ia(conn, "2025-2026")
    cur = conn.cursor()
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = '2025-2026'",
        (IA,),
    )
    session_id = cur.fetchone()[0]
    for kind, number in (
        ("HSB", 4),
        ("HSB", 20),
        ("HF", 448),
        ("SSB", 1003),
        ("SF", 1),
        ("SF", 329),
    ):
        cur.execute(
            "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
            " base_number, identifier, title, stage, content_hash, changed_at)"
            " values (%s, %s, %s, %s, %s, %s, %s, 'in_committee', '\\x00', now())",
            (
                IA,
                session_id,
                "ia-lower" if kind.startswith("H") else "ia-upper",
                kind,
                number,
                f"{kind} {number}",
                f"Title of {kind} {number}",
            ),
        )  # fmt: skip
    # The committee comes from the rosters in production; the meeting links to it by name.
    for chamber, name in (
        ("ia-lower", "Commerce"),
        ("ia-lower", "Education"),
        ("ia-upper", "Commerce"),
        ("ia-upper", "Judiciary"),
        ("ia-upper", "Transportation"),
    ):
        cur.execute(
            "insert into core.committees (jurisdiction_id, chamber_id, name, source_key)"
            " values (%s, %s, %s, %s)",
            (IA, chamber, name, f"test-roster/{chamber}/{name}"),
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


def test_a_house_window_parses_status_and_bills() -> None:
    meetings = {m.key: m for m in H.parse(body("house-2025.html"), "H")}
    cancelled = meetings["H:696:20250113:1400"]
    assert cancelled.status == "cancelled"
    assert cancelled.chamber_id == "ia-lower"
    assert cancelled.committee_name == "Commerce"
    assert cancelled.session_identifier == "2025-2026"
    sub = meetings["H:686:20250121:1215"]
    assert sub.committee_name == "Education"
    assert sub.location == "House Lounge 2"
    assert sub.starts_at.astimezone(CENTRAL).strftime("%Y-%m-%d %H:%M") == "2025-01-21 12:15"
    assert [i.bill.identifier for i in sub.items if i.bill] == ["HSB 4"]
    changed = meetings["H:686:20250226:1200"]
    assert changed.status == "changed"
    assert [i.bill.identifier for i in changed.items if i.bill] == ["HF 448"]
    assert meetings["H:694:20250114:1000"].status == "scheduled"


def test_a_senate_window_keeps_its_chamber_and_cancellations() -> None:
    meetings = {m.key: m for m in H.parse(body("senate-2025.html"), "S")}
    assert meetings["S:697:20250121:0930"].chamber_id == "ia-upper"
    assert [i.bill.identifier for i in meetings["S:697:20250121:0930"].items if i.bill] == [
        "SSB 1003"
    ]
    assert meetings["S:691:20250122:1100"].status == "cancelled"
    assert [i.bill.identifier for i in meetings["S:691:20250122:1410"].items if i.bill] == ["SF 1"]


def test_the_recorded_upcoming_window_parses() -> None:
    house = H.parse(body("house-upcoming.html"), "H")
    assert [(m.committee_name, m.starts_at.astimezone(CENTRAL).date()) for m in house] == [
        ("Administrative Rules Review Committee", date(2026, 12, 14)),
        ("Revenue Estimating Conference", date(2026, 12, 14)),
    ]


# --- live ----------------------------------------------------------------------------------------


def test_a_live_run_writes_the_hearings_and_tells_ahead_bills(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    result = run(conn, store, routes(NOW), NOW)
    assert result.status == "succeeded", result.errors
    status, starts, chamber, committee, linked, bills = hearing(
        conn, "ia-legis:hearing:H:696:20250121:1500"
    )
    assert status == "scheduled" and chamber == "ia-lower" and linked is True
    assert committee == "Commerce"
    assert starts.astimezone(CENTRAL).strftime("%Y-%m-%d %H:%M") == "2025-01-21 15:00"
    assert bills == []
    assert ("HSB 4", "hearing.scheduled") in events_of(conn, result.run_id)
    assert ("HF 448", "hearing.scheduled") in events_of(conn, result.run_id)
    assert hearing(conn, "ia-legis:hearing:H:696:20250113:1400")[0] == "cancelled"


def test_the_same_window_again_writes_nothing(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    run(conn, store, routes(NOW), NOW)
    before = count(conn, "select count(*) from core.hearings")
    again = run(conn, store, routes(NOW), NOW + timedelta(minutes=5))
    assert_idempotent(conn, again)
    assert count(conn, "select count(*) from core.hearings") == before


def test_a_meeting_dropped_from_the_upcoming_window_is_cancelled(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    run(conn, store, routes(NOW), NOW)
    dropped = without("house-2025.html", "H:696:20250121:1500")
    later = NOW + timedelta(minutes=5)
    result = run(conn, store, routes(later, house=dropped), later)
    assert result.status == "succeeded", result.errors
    assert hearing(conn, "ia-legis:hearing:H:696:20250121:1500")[0] == "cancelled"


def test_a_past_meeting_is_left_alone(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    after = datetime(2025, 1, 22, 22, 0, tzinfo=UTC)  # 4:00 PM on January 22 in Des Moines
    run(conn, store, routes(after), after)
    dropped = without("house-2025.html", "H:696:20250121:1500")
    later = after + timedelta(minutes=5)
    result = run(conn, store, routes(later, house=dropped), later)
    assert result.status == "succeeded", result.errors
    assert hearing(conn, "ia-legis:hearing:H:696:20250121:1500")[0] == "scheduled"


# --- backfill ------------------------------------------------------------------------------------


def test_the_backfill_is_resumable_and_silent(
    conn: Any, store: LocalRawStore, scratch_db: str
) -> None:
    seed(conn)
    clear_hearings(conn)
    january = {
        H.list_url("H", date(2025, 1, 1), date(2025, 1, 31)): Recorded(
            body("house-2025.html"), "text/html"
        ),
        H.list_url("S", date(2025, 1, 1), date(2025, 1, 31)): Recorded(
            body("senate-2025.html"), "text/html"
        ),
        H.list_url("H", date(2025, 2, 1), date(2025, 2, 28)): Recorded(
            body("house-2025.html"), "text/html"
        ),
        H.list_url("S", date(2025, 2, 1), date(2025, 2, 28)): Recorded(
            body("senate-2025.html"), "text/html"
        ),
    }
    first = B.run(
        conn,
        ReplayHttp(january),
        store,
        now=NOW,
        end=date(2025, 2, 28),
        limit_months=1,
    )
    assert first.status == "succeeded", first.errors
    assert count(conn, "select count(*) from core.hearings") > 0
    assert load_cursor(conn, B.KEY, IA).value["next"] == "2025-02-01"
    second = B.run(conn, ReplayHttp(january), store, now=NOW, end=date(2025, 2, 28), limit_months=1)
    assert second.status == "succeeded", second.errors
    assert load_cursor(conn, B.KEY, IA).value["next"] == "2025-03-01"
    assert events_of(conn, first.run_id) == []
    assert events_of(conn, second.run_id) == []
    assert deliveries(scratch_db) == 0
    before = count(conn, "select count(*) from core.hearings")
    again = B.run(conn, ReplayHttp(january), store, now=NOW, end=date(2025, 2, 28))
    assert_idempotent(conn, again)
    assert count(conn, "select count(*) from core.hearings") == before
