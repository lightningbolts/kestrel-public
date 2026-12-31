"""K-516 West Virginia committee hearings reach core.hearings (decision 0566).

Every page comes from tests/fixtures/wv_wvlegis_hearings, recorded once from
www.wvlegislature.gov on 2026-12-05; no test calls the site (rule 14). The interim schedule is
the real seven-day window trimmed to two meetings, one of them the Joint Committee on Children
and Families with five measures on its agenda. The House Judiciary archive is trimmed to two past
meetings and their agendas. The recent pages are the real House and Senate ones.

Checked here: the schedule and archive parse into their committee, Eastern time, chamber, status
and agenda bills; a live run writes the meetings and tells each stored ahead bill once; the same
payload twice writes nothing and records no event; the backfill writes no event and no delivery
and resumes through its cursor; a meeting dropped from the upcoming window is marked cancelled,
and a past one is left alone.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pg8000.dbapi
import pytest
from fast.kit import Recorded, ReplayHttp, assert_idempotent, count
from kestrel_ingest.adapters.wv_wvlegis import hearings as H
from kestrel_ingest.adapters.wv_wvlegis import hearings_backfill as B
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import finish_run, load_cursor, save_cursor, start_run
from wa_wslws.conftest import HOST
from wa_wslws.conftest import conn as _conn
from wa_wslws.conftest import scratch_db as _scratch_db
from wa_wslws.conftest import store as _store

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "wv_wvlegis_hearings"
EASTERN = ZoneInfo("America/New_York")
NOW = datetime(2026, 12, 6, 21, 0, tzinfo=UTC)  # 4:00 PM on December 6 in Charleston
JCCH = "wv-wvlegis:hearing:joint-committee-on-children-and-families:20261207:1600"
POSTAUD = "wv-wvlegis:hearing:post-audits-subcommittee:20261206:1700"
ARCHIVE_FEB = "wv-wvlegis:hearing:committee-on-the-judiciary:20260218:0900"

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


def interim_agenda(recid: str, abb: str) -> str:
    return f"{H.BASE}/committees/interims/Agenda.cfm?recid={recid}&abb={abb}"


def routes(now: datetime, *, schedule: bytes | None = None) -> dict[str, Recorded]:
    week = H.interim_url(now.astimezone(EASTERN).date())
    return {
        H.HOUSE_RECENT: Recorded(body("house-recent.html"), "text/html"),
        H.SENATE_RECENT: Recorded(body("senate-recent.html"), "text/html"),
        week: Recorded(schedule or body("interim-schedule-2026-12-06.html"), "text/html"),
        H.interim_url(now.astimezone(EASTERN).date() + timedelta(days=7)): Recorded(
            schedule or body("interim-schedule-2026-12-06.html"), "text/html"
        ),
        interim_agenda("5722", "POSTAUD"): Recorded(
            body("interim-agenda-5722-POSTAUD.html"), "text/html"
        ),
        interim_agenda("5707", "JCCH"): Recorded(
            body("interim-agenda-5707-JCCH.html"), "text/html"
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
    run_id = start_run(conn, H.SOURCE, H.JURISDICTION, kind)
    ctx = RunContext(conn, ReplayHttp(recorded), store, run_id, kind, now, now.date(), True)
    H.step(ctx, live=live)
    status = "partial" if ctx.errors else "succeeded"
    finish_run(conn, run_id, status, dict(ctx.counts), ctx.errors)
    return RunResult(run_id, status, ctx.counts, ctx.errors)


def without(name: str, recid: str) -> bytes:
    text = body(name).decode()
    for found in H._ROW.finditer(text):
        if f"recid={recid}" in found[0]:
            return (text[: found.start()] + text[found.end() :]).encode()
    raise AssertionError(f"no meeting {recid} in {name}")


def house_agenda(day: str) -> str:
    return f"{H.BASE}/committees/house/house_com_agendas.cfm?input={day}&chart=jud"


def seed(conn: Any) -> None:
    ensure_state(conn, "wv")
    cur = conn.cursor()
    for identifier in ("2025", "2026"):
        cur.execute(
            "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
            " values (%s, %s, %s, 'regular', true) on conflict do nothing",
            (H.JURISDICTION, identifier, identifier),
        )
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = '2026'",
        (H.JURISDICTION,),
    )
    session_id = cur.fetchone()[0]
    bills = (
        ("HB", 4022, "wv-lower"),
        ("HB", 4390, "wv-lower"),
        ("HB", 4354, "wv-lower"),
        ("HB", 4975, "wv-lower"),
        ("SB", 228, "wv-upper"),
        ("SB", 651, "wv-upper"),
        ("SJR", 9, "wv-upper"),
        ("HB", 4603, "wv-lower"),
    )
    for bill_type, number, chamber in bills:
        cur.execute(
            "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
            " base_number, identifier, title, stage, content_hash, changed_at)"
            " values (%s, %s, %s, %s, %s, %s, %s, 'in_committee', '\\x00', now())"
            " on conflict do nothing",
            (
                H.JURISDICTION,
                session_id,
                chamber,
                bill_type,
                number,
                f"{bill_type} {number}",
                f"Title of {bill_type} {number}",
            ),
        )
    for chamber, name, key in (
        ("wv-lower", "Committee on the Judiciary", "test/wv/jud"),
        (None, "Joint Committee on Children and Families", "test/wv/jcch"),
        (None, "Post Audits Subcommittee", "test/wv/posta"),
        (None, "Joint Standing Committee on Finance", "test/wv/fin"),
    ):
        cur.execute(
            "insert into core.committees (jurisdiction_id, chamber_id, name, source_key)"
            " values (%s, %s, %s, %s) on conflict (source_key) do nothing",
            (H.JURISDICTION, chamber, name, key),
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


def test_the_interim_schedule_parses_its_committee_time_and_agenda() -> None:
    meetings = {m.key: m for m in H.parse_interim(body("interim-schedule-2026-12-06.html"))}
    meeting = meetings["joint-committee-on-children-and-families:20261207:1600"]
    assert meeting.chamber_id is None
    assert meeting.kind == "joint_committee"
    assert meeting.committee_name == "Joint Committee on Children and Families"
    assert meeting.starts_at.astimezone(EASTERN).strftime("%Y-%m-%d %H:%M") == "2026-12-07 16:00"
    assert meeting.location == "Senate Judiciary"
    assert meeting.status == "scheduled"
    agenda = H.parse_agenda(body("interim-agenda-5707-JCCH.html"), meeting)
    assert [i.description for i in agenda.items] == [
        "HB 4975",
        "HB 4390",
        "HB 4354",
        "HB 4022",
        "SB 228",
    ]
    assert {i.bill.bill_type for i in agenda.items if i.bill} == {"HB", "SB"}


def test_the_previous_agendas_table_parses_a_past_meeting_as_held() -> None:
    meetings = {m.key: m for m in H.parse_archive(body("house-archive-jud.html"), "wv-lower", NOW)}
    meeting = meetings["committee-on-the-judiciary:20260218:0900"]
    assert meeting.chamber_id == "wv-lower"
    assert meeting.committee_name == "Committee on the Judiciary"
    assert meeting.location == "House Judiciary Committee Room 410"
    assert meeting.starts_at.astimezone(EASTERN).strftime("%Y-%m-%d %H:%M") == "2026-02-18 09:00"
    assert meeting.status == "held"
    assert meeting.agenda_url.endswith("input=02/18/2026&chart=jud")
    agenda = H.parse_agenda(body("house-agenda-jud-2026-02-18.html"), meeting)
    assert agenda.status == "held"
    assert [i.description for i in agenda.items][:3] == ["HB 4603", "HB 4656", "HB 4799"]


def test_an_archive_link_with_spaces_is_encoded() -> None:
    # Recorded 2026-12-05 from the House Energy archive (K-565): its links read
    # "input=November 9, 2026", and urllib refused them as control characters.
    meetings = H.parse_archive(body("house-archive-ent.html"), "wv-lower", NOW)
    urls = [m.agenda_url for m in meetings if m.agenda_url]
    assert urls
    assert all(" " not in u and "\n" not in u for u in urls)
    assert any("input=November%209,%202026" in u for u in urls)


# --- live ----------------------------------------------------------------------------------------


def test_a_live_run_writes_the_hearings_and_tells_ahead_bills(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    result = run(conn, store, routes(NOW), NOW)
    assert result.status == "succeeded", result.errors
    status, starts, chamber, committee, linked, bills = hearing(conn, JCCH)
    assert status == "scheduled" and chamber is None and linked is True
    assert committee == "Joint Committee on Children and Families"
    assert starts.astimezone(EASTERN).strftime("%Y-%m-%d %H:%M") == "2026-12-07 16:00"
    assert bills == ["HB 4022", "HB 4354", "HB 4390", "HB 4975", "SB 228"]
    assert [e for e in events_of(conn, result.run_id) if e[1] == "hearing.scheduled"] == [
        ("HB 4022", "hearing.scheduled"),
        ("HB 4354", "hearing.scheduled"),
        ("HB 4390", "hearing.scheduled"),
        ("HB 4975", "hearing.scheduled"),
        ("SB 228", "hearing.scheduled"),
    ]
    assert hearing(conn, POSTAUD)[0] == "scheduled"


def test_the_same_payload_again_writes_nothing(conn: Any, store: LocalRawStore) -> None:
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
    dropped = without("interim-schedule-2026-12-06.html", "5707")
    later = NOW + timedelta(minutes=5)
    result = run(conn, store, routes(later, schedule=dropped), later)
    assert result.status == "succeeded", result.errors
    assert hearing(conn, JCCH)[0] == "cancelled"
    assert ("HB 4022", "hearing.changed") in events_of(conn, result.run_id)


# --- backfill ------------------------------------------------------------------------------------


def test_the_first_live_load_is_a_silent_backfill(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    result = H.run_live(conn, ReplayHttp(routes(NOW)), store, now=NOW)
    assert result is not None and result.status == "succeeded", result and result.errors
    assert result.counts["changed"] > 0
    assert events_of(conn, result.run_id) == []
    assert hearing(conn, JCCH)[0] == "scheduled"


def test_the_backfill_is_resumable_and_silent(
    conn: Any, store: LocalRawStore, scratch_db: str
) -> None:
    seed(conn)
    clear_hearings(conn)
    save_cursor(
        conn,
        B.KEY,
        H.JURISDICTION,
        Cursor(
            {
                "phase": "house",
                "codes": ["jud"],
                "code": 0,
                "next": "2026-12-06",
                "end": "2026-12-12",
            }
        ),
    )
    recorded = {
        H.archive_url("wv-lower", "jud"): Recorded(body("house-archive-jud.html"), "text/html"),
        house_agenda("02/18/2026"): Recorded(body("house-agenda-jud-2026-02-18.html"), "text/html"),
        house_agenda("03/11/2026"): Recorded(body("house-agenda-jud-2026-03-11.html"), "text/html"),
    }
    first = B.run(conn, ReplayHttp(recorded), store, now=NOW, limit=1)
    assert first.status == "succeeded", first.errors
    assert count(conn, "select count(*) from core.hearings") == 2
    assert load_cursor(conn, B.KEY, H.JURISDICTION).value["code"] == 1
    assert events_of(conn, first.run_id) == []

    senate_codes = re.findall(
        r"SenateCommittee\.cfm\?Chart=([a-z0-9]+)",
        body("senate-main.html").decode("utf-8", "replace"),
        re.I,
    )
    for code in dict.fromkeys(c.lower() for c in senate_codes):
        recorded[H.archive_url("wv-upper", code)] = Recorded(
            body("senate-archive-empty.html"), "text/html"
        )
    recorded[H.SENATE_MAIN] = Recorded(body("senate-main.html"), "text/html")
    second = B.run(conn, ReplayHttp(recorded), store, now=NOW, limit=1)
    assert second.status == "succeeded", second.errors
    assert load_cursor(conn, B.KEY, H.JURISDICTION).value["phase"] == "senate"
    assert events_of(conn, second.run_id) == []
    assert deliveries(scratch_db) == 0
    before = count(conn, "select count(*) from core.hearings")
    third = B.run(conn, ReplayHttp(recorded), store, now=NOW, limit=1)
    assert_idempotent(conn, third)
    assert count(conn, "select count(*) from core.hearings") == before
