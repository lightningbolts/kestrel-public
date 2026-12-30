"""K-510: Florida House and Senate committee meetings (decision 0560).

The House schedule for 2/10/2026, the 15112/15127 meeting notices, the Senate committee list,
the AG 2026 meeting records and the 6811/6784 notice PDFs were recorded once on 2026-12-05 from
flhouse.gov and flsenate.gov; no test calls the live source (rule 14). The committee page files
keep the real page and replace its table body with the one real row under test.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fast.kit import Recorded, ReplayHttp, count
from kestrel_ingest.adapters.fl_flhouse import hearings
from kestrel_ingest.adapters.fl_flhouse.hearings import (
    HEARINGS_SOURCE,
    PREFIX,
    SENATE_PAGE,
    parse_house_notice,
    parse_house_schedule,
    parse_senate_committees,
    parse_senate_notice,
    parse_senate_page,
)
from kestrel_ingest.adapters.fl_flhouse.parse import FL
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor
from wa_wslws.conftest import conn as _conn  # noqa: F401  (pytest fixtures)
from wa_wslws.conftest import scratch_db  # noqa: F401  (pytest fixtures)
from wa_wslws.conftest import store as _store  # noqa: F401  (pytest fixtures)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "fl_flhouse_hearings"
NOW = datetime(2026, 1, 25, 15, 0, tzinfo=UTC)  # 10 AM in Tallahassee
H15112 = "fl-flhouse:hearing:house:15112"
H15127 = "fl-flhouse:hearing:house:15127"
S6811 = "fl-flhouse:hearing:senate:AG:6811"


@pytest.fixture
def db(request: pytest.FixtureRequest) -> Any:
    return request.getfixturevalue("_conn")


@pytest.fixture
def raw(request: pytest.FixtureRequest) -> LocalRawStore:
    return request.getfixturevalue("_store")  # type: ignore[no-any-return]


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def house_routes(schedule: str, day: date) -> dict[str, Recorded]:
    return {
        hearings.HOUSE_SCHEDULE.format(day=f"{day + timedelta(days=i):%m-%d-%Y}"): Recorded(
            fixture(schedule), "text/html"
        )
        for i in range(hearings.LIVE_DAYS + 1)
    }


def routes(
    schedule: str = "house-schedule-15112.html",
    senate_page: str = "senate-AG-2026-6811.html",
    day: date | None = None,
) -> ReplayHttp:
    out = {
        **house_routes(schedule, day or NOW.astimezone(hearings.ZONE).date()),
        hearings.HOUSE_NOTICE.format(identifier="15112"): Recorded(
            fixture("house-notice-15112.html"), "text/html"
        ),
        hearings.HOUSE_NOTICE.format(identifier="15127"): Recorded(
            fixture("house-notice-15127.html"), "text/html"
        ),
        SENATE_PAGE.format(code="AG", year=2026): Recorded(fixture(senate_page), "text/html"),
        hearings.SENATE_NOTICE.format(code="AG", identifier="6811"): Recorded(
            fixture("senate-notice-6811.pdf"), "application/pdf"
        ),
        hearings.SENATE_NOTICE.format(code="AG", identifier="6784"): Recorded(
            fixture("senate-notice-6784.pdf"), "application/pdf"
        ),
    }
    return ReplayHttp(out)


def seed(db: Any) -> None:
    ensure_state(db, "fl")
    cur = db.cursor()
    for identifier, start, end in (
        ("2025", "2025-03-04", "2025-05-02"),
        ("2026", "2026-01-13", "2026-03-13"),
    ):
        cur.execute(
            "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
            " start_date, end_date) values (%s, %s, %s, 'regular', true, %s, %s)",
            (FL, identifier, f"{identifier} Regular Session", start, end),
        )
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = '2026'",
        (FL,),
    )
    session = cur.fetchone()[0]
    for number in (33, 99, 189, 387, 465, 679, 767, 797, 929, 885, 1137, 1307, 1343):
        cur.execute(
            "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
            " base_number, identifier, title, stage, content_hash, changed_at)"
            " values (%s, %s, 'fl-lower', 'HB', %s, %s, %s, 'in_committee', '\\x00', now())",
            (FL, session, number, f"HB {number}", f"Title of HB {number}"),
        )
    cur.execute(
        "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
        " base_number, identifier, title, stage, content_hash, changed_at)"
        " values (%s, %s, 'fl-upper', 'SB', 962, 'SB 962', 'Title of SB 962',"
        " 'in_committee', '\\x00', now())",
        (FL, session),
    )
    for name, key, chamber in (
        ("Commerce", "test/fl/commerce", "fl-lower"),
        ("Agriculture", "test/fl/agriculture", "fl-upper"),
    ):
        cur.execute(
            "insert into core.committees (jurisdiction_id, chamber_id, name, classification,"
            " source_key) values (%s, %s, %s, 'committee', %s)",
            (FL, chamber, name, key),
        )
    db.commit()


def run(
    db: Any, raw: LocalRawStore, http: ReplayHttp, now: datetime = NOW, seed_committees: bool = True
) -> Any:
    if seed_committees:
        held = load_cursor(db, HEARINGS_SOURCE, FL).value
        if not held.get("committees"):
            save_cursor(db, HEARINGS_SOURCE, FL, Cursor({**held, "committees": ["AG"]}))
    today = now.astimezone(hearings.ZONE).date()
    return hearings.run_cycle(
        db, http, raw, kind="live", now=now, today=today, floors=date(2025, 1, 1)
    )


def hearing(db: Any, key: str) -> tuple[Any, ...]:
    cur = db.cursor()
    cur.execute(
        "select h.status, h.starts_at, c.name, h.location,"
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


def test_the_house_schedule_names_its_meetings() -> None:
    found = parse_house_schedule(fixture("house-schedule-15112.html"), date(2026, 2, 10))
    assert [r.source_key for r in found] == [H15112]
    ref = found[0]
    assert ref.committee == "Commerce"
    assert ref.day == date(2026, 2, 10)
    assert ref.at == datetime.min.time().replace(hour=12, minute=30)
    assert ref.location == "Sumner Hall (404 HOB)"

    notice = parse_house_notice(fixture("house-notice-15112.html"), ref)
    assert notice.location == "Sumner Hall (404 HOB)"
    assert [i.bill.identifier for i in notice.items if i.bill][:3] == ["HB 33", "HB 99", "HB 189"]
    assert len([i for i in notice.items if i.bill]) == 13


def test_the_senate_committee_page_and_notice() -> None:
    codes = parse_senate_committees(fixture("senate-committees.html"))
    assert "AG" in codes and len(codes) == 25
    refs = parse_senate_page(fixture("senate-AG-2026-6811.html"), "AG", 2026)
    assert [r.identifier for r in refs] == ["6811"]
    ref = refs[0]
    assert ref.committee == "Agriculture"
    assert ref.day == date(2026, 2, 3)
    assert ref.at == datetime.min.time().replace(hour=15, minute=30)

    notice = parse_senate_notice(fixture("senate-notice-6811.pdf"), ref)
    assert notice.location == "301 Senate Building"
    assert [i.bill.identifier for i in notice.items if i.bill] == ["SB 962"]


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
        == 2
    )
    assert hearing(db, H15112)[0] == "scheduled"
    assert hearing(db, H15112)[1] == datetime(2026, 2, 10, 12, 30, tzinfo=hearings.ZONE)
    assert hearing(db, H15112)[2] == "Commerce"
    assert hearing(db, H15112)[4] == [
        "HB 33",
        "HB 99",
        "HB 189",
        "HB 387",
        "HB 465",
        "HB 679",
        "HB 767",
        "HB 797",
        "HB 929",
        "HB 1137",
        "HB 1307",
        "HB 1343",
        "HB 885",
    ]
    assert hearing(db, S6811)[0] == "scheduled"
    assert hearing(db, S6811)[2] == "Agriculture"
    assert hearing(db, S6811)[4] == ["SB 962"]
    stored = count(db, "select count(*) from ingest.raw_objects")

    second = run(db, raw, routes(), NOW + timedelta(minutes=5))
    assert second.status == "succeeded", second.errors
    assert count(db, "select count(*) from core.hearings") == 2
    assert count(db, "select count(*) from ingest.raw_objects") == stored
    assert count(db, "select count(*) from core.bill_events") == 0


def test_a_dropped_future_house_meeting_is_cancelled(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    before = datetime(2026, 2, 9, 15, 0, tzinfo=UTC)  # 10 AM on 2/9
    run(db, raw, routes(day=before.date()), before)
    assert hearing(db, H15112)[0] == "scheduled"
    result = run(
        db,
        raw,
        routes("house-schedule-15127.html", day=date(2026, 2, 10)),
        datetime(2026, 2, 10, 13, 0, tzinfo=UTC),  # 8 AM on 2/10
    )
    assert result.status == "succeeded", result.errors
    assert hearing(db, H15112)[0] == "cancelled"


def test_a_past_house_meeting_is_left_alone(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    after = datetime(2026, 2, 11, 15, 0, tzinfo=UTC)
    run(db, raw, routes(day=after.date()), after)
    assert hearing(db, H15112)[0] == "scheduled"
    result = run(
        db,
        raw,
        routes("house-schedule-15127.html", day=(after + timedelta(days=1)).date()),
        after + timedelta(days=1),
    )
    assert result.status == "succeeded", result.errors
    assert hearing(db, H15112)[0] == "scheduled"


def test_the_backfill_writes_no_events_links_bills_and_resumes(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    save_cursor(
        db,
        HEARINGS_SOURCE,
        FL,
        Cursor(
            {
                "day": "2026-02-10",
                "until": "2026-02-10",
                "committees": ["AG"],
                "code": 0,
                "year": 1,
                "row": 0,
            }
        ),
    )
    first = hearings.run_hearings_backfill(
        db, routes(day=date(2026, 2, 10)), raw, now=datetime(2026, 12, 5, 15, tzinfo=UTC)
    )
    assert first is not None and first.status == "succeeded", first and first.errors
    assert count(db, "select count(*) from core.bill_events") == 0
    assert hearing(db, H15112)[0] == "scheduled"
    assert hearing(db, H15112)[2] == "Commerce"
    assert hearing(db, S6811)[0] == "scheduled"
    assert hearing(db, S6811)[4] == ["SB 962"]
    stored = count(db, "select count(*) from ingest.raw_objects")

    again = hearings.run_hearings_backfill(
        db, ReplayHttp({}), raw, now=datetime(2026, 12, 5, 15, tzinfo=UTC)
    )
    assert again is not None and again.status == "succeeded", again and again.errors
    assert count(db, "select count(*) from ingest.raw_objects") == stored
