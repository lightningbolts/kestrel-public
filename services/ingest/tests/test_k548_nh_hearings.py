"""K-548 New Hampshire committee hearings from the General Court calendar (decision 0601).

The current `GetEvents` answers were recorded once from `gc.nh.gov` on 2026-12-05; no test calls
the site (rule 14). They hold only non-committee meetings, so every event is skipped. The two
committee hearings were recorded from the same site's event details pages: a House
Transportation hearing (event 1000, 2025-03-04, HB bills) and a Senate Energy and Natural
Resources hearing (event 1014, 2025-03-04, SB bills). The calendar keeps no archive, so those
two historical entries are written in the recorded feed's own shape; the shape itself is the
recorded 2026-12-05 answer.

Checked here: a House and a Senate hearing parse into chamber, committee, Eastern start,
location and agenda bills; a live run stores them and tells each bill once; the same payloads
twice write nothing; the backfill writes no event and no delivery; and a future hearing that
leaves the answer is marked cancelled.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from fast.kit import Recorded, ReplayHttp, assert_idempotent, count, run_events
from kestrel_ingest.adapters.nh_gencourt import hearings as H
from kestrel_ingest.adapters.nh_gencourt.live import ensure_session
from kestrel_ingest.adapters.nh_gencourt.parse import NH
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult
from wa_wslws.conftest import HOST
from wa_wslws.conftest import conn as _conn
from wa_wslws.conftest import scratch_db as _scratch_db
from wa_wslws.conftest import store as _store

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "nh_gencourt_hearings"
EASTERN = H.ZONE
NOW = datetime(2025, 3, 3, 12, 0, tzinfo=UTC)  # 7:00 AM in Concord, a day before both hearings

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


def empty_feed() -> bytes:
    """The same SOAP envelope with no events, as a feed that dropped both meetings."""
    text = body("events-2025-03-04-house.xml").decode()
    start = text.index("<GetEventsResult")
    begin = text.index(">", start) + 1
    return (text[:begin] + "[]" + text[text.index("</GetEventsResult>") :]).encode()


def routes(
    *,
    house: str = "events-2025-03-04-house.xml",
    senate: str = "events-2025-03-04-senate.xml",
) -> dict[str, Recorded]:
    return {
        H.HOUSE + H.EVENTS: Recorded(body(house), "text/xml"),
        H.SENATE + H.EVENTS: Recorded(body(senate), "text/xml"),
        H.HOUSE + "eventDetails.aspx?event=1000&et=2": Recorded(
            body("event-1000.html"), "text/html"
        ),
        H.SENATE + "eventDetails.aspx?event=1014&et=2": Recorded(
            body("event-1014.html"), "text/html"
        ),
    }


def run(
    conn: Any,
    store: LocalRawStore,
    recorded: dict[str, Recorded],
    now: datetime = NOW,
    *,
    kind: str = "live",
) -> RunResult:
    return H.run_cycle(
        conn, ReplayHttp(recorded), store, kind=kind, now=now, today=now.astimezone(EASTERN).date()
    )


def seed(conn: Any) -> None:
    ensure_session(conn, "2025")
    cur = conn.cursor()
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = '2025-2026'",
        (NH,),
    )
    session_id = cur.fetchone()[0]
    house = ["HB 212", "HB 249", "HB 298", "HB 411", "HB 414", "HB 441", "HB 461",
             "HB 489", "HB 533", "HB 594", "HB 632", "HB 758"]  # fmt: skip
    senate = ["SB 231", "SB 232", "SB 235", "SB 236", "SB 237"]
    for identifier in [*house, *senate]:
        btype, number = identifier.split()
        cur.execute(
            "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
            " base_number, identifier, title, stage, content_hash, changed_at)"
            " values (%s, %s, %s, %s, %s, %s, %s, 'in_committee', '\\x00', now())",
            (NH, session_id, "nh-lower" if btype == "HB" else "nh-upper", btype, int(number),
             identifier, f"Title of {identifier}"),
        )  # fmt: skip
    for chamber, name in (("nh-lower", "TRANSPORT"), ("nh-upper", "ENR")):
        cur.execute(
            "insert into core.committees (jurisdiction_id, chamber_id, name, source_key)"
            " values (%s, %s, %s, %s)",
            (NH, chamber, name, f"test-roster/{chamber}"),
        )
    conn.commit()


def hearing(conn: Any, key: str) -> tuple[Any, ...]:
    cur = conn.cursor()
    cur.execute(
        "select h.status, h.starts_at, h.chamber_id, c.name, h.committee_id is not null,"
        " h.location, h.kind,"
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
    """The normalizer role cannot read app.deliveries, so ask the local superuser."""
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


def test_the_current_feed_holds_no_committee_hearings() -> None:
    """Every event in the recorded 2026-12-05 answers is a green meeting, not a hearing."""
    assert H.parse_events(body("events-2026-12-05-house.xml"), H.HOUSE, NOW) == []
    assert H.parse_events(body("events-2026-12-05-senate.xml"), H.SENATE, NOW) == []


def test_house_and_senate_hearings_parse_with_their_bills() -> None:
    house = H.parse_events(body("events-2025-03-04-house.xml"), H.HOUSE, NOW)
    senate = H.parse_events(body("events-2025-03-04-senate.xml"), H.SENATE, NOW)
    assert [(e.event_id, e.committee) for e in house] == [(1000, "TRANSPORT")]
    assert [(e.event_id, e.committee) for e in senate] == [(1014, "ENR")]
    assert house[0].starts_at.astimezone(EASTERN).strftime("%Y-%m-%d %H:%M") == "2025-03-04 10:00"
    assert senate[0].starts_at.astimezone(EASTERN).strftime("%Y-%m-%d %H:%M") == "2025-03-04 09:00"
    assert house[0].status == "scheduled" and senate[0].status == "scheduled"
    assert [b.identifier for b in H.parse_details(body("event-1000.html")).bills] == [
        "HB 212", "HB 249", "HB 298", "HB 411", "HB 414", "HB 441", "HB 461",
        "HB 489", "HB 533", "HB 594", "HB 632", "HB 758",
    ]  # fmt: skip
    assert [b.identifier for b in H.parse_details(body("event-1014.html")).bills] == [
        "SB 231", "SB 232", "SB 235", "SB 236", "SB 237",
    ]  # fmt: skip


def test_the_two_feeds_give_each_hearing_its_chamber() -> None:
    house = H.parse_events(body("events-2025-03-04-house.xml"), H.HOUSE, NOW)
    senate = H.parse_events(body("events-2025-03-04-senate.xml"), H.SENATE, NOW)
    found = {e.event_id: e for e in H.combine(house, senate)}
    assert found[1000].chamber_id == "nh-lower"
    assert found[1014].chamber_id == "nh-upper"
    both = H.combine(house, [replace(e, event_id=1000) for e in senate])
    assert {e.event_id: e.chamber_id for e in both}[1000] is None


# --- live ----------------------------------------------------------------------------------------


def test_a_live_run_stores_the_hearings_and_their_bills(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    result = run(conn, store, routes())
    assert result.status == "succeeded", result.errors
    house = hearing(conn, "nh-gencourt:hearing:1000")
    assert house[0] == "scheduled" and house[2] == "nh-lower" and house[4] is True
    assert house[3] == "TRANSPORT" and house[5] == "Legislative Office Building, Room 203"
    assert house[1].astimezone(EASTERN).strftime("%Y-%m-%d %H:%M") == "2025-03-04 10:00"
    assert house[6] == "committee"
    assert house[7] == [
        "HB 212", "HB 249", "HB 298", "HB 411", "HB 414", "HB 441", "HB 461",
        "HB 489", "HB 533", "HB 594", "HB 632", "HB 758",
    ]  # fmt: skip
    senate = hearing(conn, "nh-gencourt:hearing:1014")
    assert senate[0] == "scheduled" and senate[2] == "nh-upper" and senate[4] is True
    assert senate[3] == "ENR" and senate[5] == "State House, Room 103"
    assert senate[1].astimezone(EASTERN).strftime("%Y-%m-%d %H:%M") == "2025-03-04 09:00"
    assert senate[7] == ["SB 231", "SB 232", "SB 235", "SB 236", "SB 237"]
    told = run_events(conn, result.run_id)
    assert told.count(("HB 212", "hearing.scheduled")) == 1
    assert told.count(("SB 231", "hearing.scheduled")) == 1


def test_the_same_payloads_again_write_nothing(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    run(conn, store, routes())
    before = count(conn, "select count(*) from core.hearings")
    again = run(conn, store, routes(), NOW + timedelta(hours=1))
    assert_idempotent(conn, again)
    assert count(conn, "select count(*) from core.hearings") == before


def test_a_hearing_that_leaves_the_feed_while_still_ahead_is_cancelled(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    run(conn, store, routes())
    after = routes()
    after[H.SENATE + H.EVENTS] = Recorded(empty_feed(), "text/xml")
    result = run(conn, store, after, NOW + timedelta(hours=1))
    assert result.status == "succeeded", result.errors
    assert hearing(conn, "nh-gencourt:hearing:1014")[0] == "cancelled"
    assert hearing(conn, "nh-gencourt:hearing:1000")[0] == "scheduled"


def test_a_hearing_still_in_the_feed_is_held_once_past(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    result = run(conn, store, routes(), datetime(2025, 3, 4, 20, 0, tzinfo=UTC))
    assert hearing(conn, "nh-gencourt:hearing:1000")[0] == "held"
    assert hearing(conn, "nh-gencourt:hearing:1014")[0] == "held"
    # Past is not news: a first sight of a past meeting records no event (rule 5).
    assert run_events(conn, result.run_id) == []


# --- backfill ------------------------------------------------------------------------------------


def test_the_backfill_writes_no_events_and_no_deliveries(
    conn: Any, store: LocalRawStore, scratch_db: str
) -> None:
    seed(conn)
    clear_hearings(conn)
    first = run(conn, store, routes(), kind="backfill")
    assert first.status == "succeeded", first.errors
    assert first.counts["changed"] >= 2
    assert run_events(conn, first.run_id) == []
    assert deliveries(scratch_db) == 0
    assert count(conn, "select count(*) from core.hearings") == 2
    again = run(conn, store, routes(), NOW + timedelta(minutes=5), kind="backfill")
    assert_idempotent(conn, again)
    assert count(conn, "select count(*) from core.hearings") == 2
