"""K-510: Pennsylvania committee meetings (decision 0560).

The two RSS schedules, the archive JSON rows (a real subset of the source's answer) and the
archive detail pages were recorded once on 2026-12-05 from palegis.us; no test calls the live
source (rule 14). The archive subset keeps the Agriculture & Rural Affairs meeting on SB 1485,
the cancelled Appropriations meeting, and one 2025 Health meeting with four bills.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Any

import pytest
from fast.kit import Recorded, ReplayHttp, count
from kestrel_ingest.adapters.pa_palegis import hearings
from kestrel_ingest.adapters.pa_palegis.hearings import (
    HEARINGS_SOURCE,
    PREFIX,
    archive_url,
    parse_archive,
    parse_rss,
)
from kestrel_ingest.adapters.pa_palegis.parse import PA
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import save_cursor
from wa_wslws.conftest import conn as _conn  # noqa: F401  (pytest fixtures)
from wa_wslws.conftest import scratch_db  # noqa: F401  (pytest fixtures)
from wa_wslws.conftest import store as _store  # noqa: F401  (pytest fixtures)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "pa_palegis_hearings"
NOW = datetime(2026, 12, 5, 15, 0, tzinfo=UTC)  # 10 AM in Harrisburg
H_2026 = "pa-palegis:hearing:house:2026-12-17:center-for-rural-pennsylvania:1000"
S_2026 = "pa-palegis:hearing:senate:2026-12-17:center-for-rural-pennsylvania:1000"
SB1485 = "pa-palegis:hearing:house:2026-10-19:agriculture-and-rural-affairs:1145"
CANCELLED = "pa-palegis:hearing:house:2026-11-10:appropriations:0000"
HB2025 = "pa-palegis:hearing:house:2025-12-17:health:1000"


@pytest.fixture
def db(request: pytest.FixtureRequest) -> Any:
    return request.getfixturevalue("_conn")


@pytest.fixture
def raw(request: pytest.FixtureRequest) -> LocalRawStore:
    return request.getfixturevalue("_store")  # type: ignore[no-any-return]


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def detail(name: str) -> Recorded:
    return Recorded(fixture(f"meeting-{name}.html"), "text/html")


def routes(house: bytes | None = None) -> ReplayHttp:
    base = "https://www.palegis.us/house/committees/meeting-archive?MeetingId="
    return ReplayHttp(
        {
            hearings.RSS["H"]: Recorded(
                house or fixture("house-schedule.rss"), "application/rss+xml"
            ),
            hearings.RSS["S"]: Recorded(fixture("senate-schedule.rss"), "application/rss+xml"),
            archive_url(2026, "H"): Recorded(
                fixture("archive-house-2026.json"), "application/json"
            ),
            archive_url(2025, "H"): Recorded(
                fixture("archive-house-2025.json"), "application/json"
            ),
            f"{base}5859": detail("5859"),
            f"{base}5215": detail("5215"),
            f"{base}5228": detail("5228"),
        }
    )


def seed(db: Any) -> None:
    ensure_state(db, "pa")
    cur = db.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2025-2026', '2025-2026 Regular Session',"
        " 'biennium', true, '2025-01-07', '2026-12-31')",
        (PA,),
    )
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = '2025-2026'",
        (PA,),
    )
    session = cur.fetchone()[0]
    for kind, number in (("SB", 1485), ("HB", 1202), ("HB", 1851), ("HR", 379), ("HR", 382)):
        cur.execute(
            "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
            " base_number, identifier, title, stage, content_hash, changed_at)"
            " values (%s, %s, 'pa-lower', %s, %s, %s, %s, 'in_committee', '\\x00', now())",
            (PA, session, kind, number, f"{kind} {number}", f"Title of {kind} {number}"),
        )
    for name, key in (
        ("Agriculture and Rural Affairs", "test/pa/ag"),
        ("Health", "test/pa/health"),
        ("Appropriations", "test/pa/appr"),
    ):
        cur.execute(
            "insert into core.committees (jurisdiction_id, chamber_id, name, classification,"
            " source_key) values (%s, 'pa-lower', %s, 'committee', %s)",
            (PA, name, key),
        )
    db.commit()


def run(db: Any, raw: LocalRawStore, http: ReplayHttp, now: datetime = NOW) -> Any:
    today = now.astimezone(hearings.ZONE).date()
    return hearings.run_cycle(
        db, http, raw, kind="live", now=now, today=today, floors=date(2025, 1, 1)
    )


def hearing(db: Any, key: str) -> tuple[Any, ...]:
    cur = db.cursor()
    cur.execute(
        "select h.status, h.starts_at, c.name,"
        " array(select b.identifier from core.hearing_items i join core.bills b on b.id = i.bill_id"
        "  where i.hearing_id = h.id order by i.ordinal)"
        " from core.hearings h left join core.committees c on c.id = h.committee_id"
        " where h.source_key = %s",
        (key,),
    )
    row = cur.fetchone()
    db.commit()
    return tuple(row) if row is not None else ()


# --- parse -------------------------------------------------------------------------------------


def test_both_rss_schedules_name_their_meetings() -> None:
    house = parse_rss(fixture("house-schedule.rss"), "H", hearings.RSS["H"])
    assert [m.source_key for m in house] == [
        "pa-palegis:hearing:house:2026-12-03:independent-regulatory-review-commission:1000",
        "pa-palegis:hearing:house:2026-12-10:pennsylvania-commission-on-sentencing:1100",
        H_2026,
    ]
    assert house[0].starts_at == datetime(2026, 12, 3, 10, 0, tzinfo=hearings.ZONE)
    assert house[0].committee_name == "Independent Regulatory Review Commission"
    assert house[0].chamber_id == "pa-lower"
    senate = parse_rss(fixture("senate-schedule.rss"), "S", hearings.RSS["S"])
    assert senate[0].chamber_id == "pa-upper"


def test_the_archive_gives_a_bill_agenda_and_a_cancelled_meeting() -> None:
    rows = parse_archive(fixture("archive-house-2026.json"))
    by_id = {r.identifier: r for r in rows}
    assert by_id["5215"].committee == "Appropriations"
    assert by_id["5859"].committee == "Agriculture and Rural Affairs"
    assert by_id["5859"].at == time(11, 45)

    bills = hearings.meeting(by_id["5859"], fixture("meeting-5859.html"), date(2026, 12, 5))
    assert bills.status == "held"
    assert bills.starts_at == datetime(2026, 10, 19, 11, 45, tzinfo=hearings.ZONE)
    assert [i.bill.identifier for i in bills.items] == ["SB 1485"]  # type: ignore[union-attr]

    cancelled = hearings.meeting(by_id["5215"], fixture("meeting-5215.html"), date(2026, 12, 5))
    assert cancelled.status == "cancelled"
    assert cancelled.items == ()


# --- database ----------------------------------------------------------------------------------


def test_a_live_run_writes_both_chambers_and_the_second_writes_nothing(
    db: Any, raw: LocalRawStore
) -> None:
    seed(db)
    first = run(db, raw, routes())
    assert first.status == "succeeded", first.errors
    assert (
        count(
            db,
            "select count(*) from core.hearings where source_key like %s",
            f"{PREFIX}%",
        )
        == 6
    )
    assert hearing(db, H_2026)[0] == "scheduled"
    assert hearing(db, H_2026)[1] == datetime(2026, 12, 17, 10, 0, tzinfo=hearings.ZONE)
    assert hearing(db, S_2026)[0] == "scheduled"
    stored = count(db, "select count(*) from ingest.raw_objects")

    second = run(db, raw, routes(), NOW + timedelta(minutes=5))
    assert second.status == "succeeded", second.errors
    assert count(db, "select count(*) from core.hearings") == 6
    assert count(db, "select count(*) from ingest.raw_objects") == stored
    assert count(db, "select count(*) from core.bill_events") == 0


def test_a_dropped_future_house_meeting_is_cancelled_and_a_past_one_is_left_alone(
    db: Any, raw: LocalRawStore
) -> None:
    seed(db)
    run(db, raw, routes())
    # The House 12/17 item leaves its feed; the Senate's copy and the past 12/3 item stay.
    chunks = fixture("house-schedule.rss").split(b"<item>")
    kept = [chunk for chunk in chunks[1:] if b"CENTER FOR RURAL" not in chunk]
    removed = [chunk for chunk in chunks[1:] if b"CENTER FOR RURAL" in chunk][0]
    tail = removed.split(b"</item>", 1)[1]  # the channel's closing tags
    dropped = chunks[0] + b"".join(b"<item>" + chunk for chunk in kept) + tail
    assert b"CENTER FOR RURAL" not in dropped
    result = run(db, raw, routes(dropped), NOW + timedelta(minutes=5))
    assert result.status == "succeeded", result.errors
    assert hearing(db, H_2026)[0] == "cancelled"
    assert hearing(db, S_2026)[0] == "scheduled"
    assert (
        hearing(
            db,
            "pa-palegis:hearing:house:2026-12-03:independent-regulatory-review-commission:1000",
        )[0]
        == "scheduled"
    )


def test_the_backfill_writes_no_events_links_bills_and_resumes(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    save_cursor(
        db,
        HEARINGS_SOURCE,
        PA,
        Cursor({"tasks": [["H", 2026], ["H", 2025]], "task": 0, "row": 0}),
    )
    first = hearings.run_hearings_backfill(db, routes(), raw, now=NOW)
    assert first is not None and first.status == "succeeded", first and first.errors
    assert count(db, "select count(*) from core.bill_events") == 0
    assert hearing(db, SB1485)[0] == "held"
    assert hearing(db, SB1485)[3] == ["SB 1485"]
    assert hearing(db, SB1485)[2] == "Agriculture and Rural Affairs"
    assert hearing(db, CANCELLED)[0] == "cancelled"
    assert hearing(db, HB2025)[0] == "held"
    assert hearing(db, HB2025)[3] == ["HB 1202", "HB 1851", "HR 379", "HR 382"]
    stored = count(db, "select count(*) from ingest.raw_objects")

    again = hearings.run_hearings_backfill(db, ReplayHttp({}), raw, now=NOW)
    assert again is not None and again.status == "succeeded", again and again.errors
    assert count(db, "select count(*) from ingest.raw_objects") == stored
    assert count(db, "select count(*) from core.bill_events") == 0
