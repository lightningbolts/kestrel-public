"""K-510: Illinois committee hearings (decision 0560).

The House schedule page with its 2/18/2025 hearing row, the committee list, one committee's
Hearings page and the 21402/21512 detail pages were recorded once from ilga.gov (the schedule
is a Wayback capture of the same page, with the other rows removed). The Senate schedule is
the current real page, which has no hearings. No test calls the live source (rule 14).
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fast.kit import Recorded, ReplayHttp, count
from kestrel_ingest.adapters.il_ilga import hearings
from kestrel_ingest.adapters.il_ilga.hearings import (
    HEARINGS_SOURCE,
    PREFIX,
    parse_committee_hearings,
    parse_committees,
    parse_detail,
    parse_schedule,
)
from kestrel_ingest.adapters.il_ilga.parse import IL
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import save_cursor
from wa_wslws.conftest import conn as _conn  # noqa: F401  (pytest fixtures)
from wa_wslws.conftest import scratch_db  # noqa: F401  (pytest fixtures)
from wa_wslws.conftest import store as _store  # noqa: F401  (pytest fixtures)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "il_ilga_hearings"
UPCOMING = datetime(2025, 2, 10, 15, 0, tzinfo=UTC)  # 9 AM in Springfield
H21402 = "il-ilga:hearing:house:21402"
H21512 = "il-ilga:hearing:house:21512"


@pytest.fixture
def db(request: pytest.FixtureRequest) -> Any:
    return request.getfixturevalue("_conn")


@pytest.fixture
def raw(request: pytest.FixtureRequest) -> LocalRawStore:
    return request.getfixturevalue("_store")  # type: ignore[no-any-return]


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def routes(house_schedule: str = "house-schedule-21402.html") -> ReplayHttp:
    base = "https://ilga.gov/House/hearings/details/3049/"
    return ReplayHttp(
        {
            hearings.SCHEDULE["H"]: Recorded(fixture(house_schedule), "text/html"),
            hearings.SCHEDULE["S"]: Recorded(fixture("senate-schedule-empty.html"), "text/html"),
            f"{base}21402": Recorded(fixture("hearing-21402.html"), "text/html"),
            f"{base}21512": Recorded(fixture("hearing-21512.html"), "text/html"),
            "https://www.ilga.gov/House/Committees/Hearings/3049": Recorded(
                fixture("committee-3049-small.html"), "text/html"
            ),
        }
    )


def seed(db: Any) -> None:
    ensure_state(db, "il")
    cur = db.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '104th', '104th General Assembly', 'biennium',"
        " true, '2025-01-08', '2026-12-31')",
        (IL,),
    )
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = '104th'",
        (IL,),
    )
    session = cur.fetchone()[0]
    for number in (1072, 1087, 1244, 1250, 1275, 1346):
        cur.execute(
            "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
            " base_number, identifier, title, stage, content_hash, changed_at)"
            " values (%s, %s, 'il-lower', 'HB', %s, %s, %s, 'in_committee', '\\x00', now())",
            (IL, session, number, f"HB {number}", f"Title of HB {number}"),
        )
    cur.execute(
        "insert into core.committees (jurisdiction_id, chamber_id, name, classification,"
        " source_key) values (%s, 'il-lower', 'Approp-Elementary & Secondary Education',"
        " 'committee', 'test/il/appr')",
        (IL,),
    )
    db.commit()


def run(db: Any, raw: LocalRawStore, http: ReplayHttp, now: datetime = UPCOMING) -> Any:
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


def test_the_schedule_names_the_hearing_and_its_room() -> None:
    found = parse_schedule(fixture("house-schedule-21402.html"), "H")
    assert [r.source_key for r in found] == [H21402]
    ref = found[0]
    assert ref.day == date(2025, 2, 18)
    assert ref.at == datetime.min.time().replace(hour=14)
    assert ref.committee == "Appropriations-Elementary & Secondary Education"
    assert ref.location == "Room 118 Capitol Building Springfield, IL"
    assert ref.detail_url == "https://ilga.gov/House/hearings/details/3049/21402"


def test_the_committee_pages_name_their_hearings() -> None:
    committees = parse_committees(fixture("committee-list-house.html"), "H")
    assert ("3049", "Approp-Elementary & Secondary Educ") in committees
    assert len(committees) > 50
    found = parse_committee_hearings(
        fixture("committee-3049-small.html"), "H", "Approp-Elementary & Secondary Education"
    )
    assert [r.source_key for r in found] == [H21512, H21402]
    assert found[0].day == date(2025, 3, 4)


def test_a_detail_page_gives_the_bills() -> None:
    ref = parse_schedule(fixture("house-schedule-21402.html"), "H")[0]
    found = parse_detail(fixture("hearing-21402.html"), ref)
    assert found.session_identifier == "104th"
    assert found.starts_at == datetime(2025, 2, 18, 14, 0, tzinfo=hearings.ZONE)
    assert found.location == "Room 118 Capitol Building Springfield, IL"
    assert [i.bill.identifier for i in found.items] == [  # type: ignore[union-attr]
        "HB1072",
        "HB1087",
        "HB1244",
        "HB1250",
        "HB1275",
        "HB1346",
    ]


# --- database ----------------------------------------------------------------------------------


def test_a_live_run_writes_the_hearing_and_the_second_writes_nothing(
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
        == 1
    )
    assert hearing(db, H21402)[0] == "scheduled"
    assert hearing(db, H21402)[3] == [
        "HB 1072",
        "HB 1087",
        "HB 1244",
        "HB 1250",
        "HB 1275",
        "HB 1346",
    ]
    stored = count(db, "select count(*) from ingest.raw_objects")

    second = run(db, raw, routes(), UPCOMING + timedelta(minutes=15))
    assert second.status == "succeeded", second.errors
    assert count(db, "select count(*) from core.hearings") == 1
    assert count(db, "select count(*) from ingest.raw_objects") == stored
    assert count(db, "select count(*) from core.bill_events") == 0


def test_a_dropped_future_hearing_is_cancelled(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    run(db, raw, routes())
    assert hearing(db, H21402)[0] == "scheduled"

    # A different real schedule still lists a hearing, but not 21402: the full upcoming list
    # dropped it while it is ahead, so it is cancelled.
    result = run(db, raw, routes("house-schedule-21512.html"), UPCOMING + timedelta(days=1))
    assert result.status == "succeeded", result.errors
    assert hearing(db, H21402)[0] == "cancelled"


def test_a_past_hearing_is_left_alone(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    later = UPCOMING + timedelta(days=10)  # after 2/18/2025
    run(db, raw, routes(), later)
    assert hearing(db, H21402)[0] == "scheduled"
    result = run(db, raw, routes("house-schedule-21512.html"), later + timedelta(days=1))
    assert result.status == "succeeded", result.errors
    assert hearing(db, H21402)[0] == "scheduled"


def test_the_backfill_writes_no_events_links_bills_and_resumes(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    save_cursor(
        db,
        HEARINGS_SOURCE,
        IL,
        Cursor(
            {
                "committees": {
                    "H": [["3049", "Approp-Elementary & Secondary Education"]],
                    "S": [],
                },
                "chamber": "H",
                "committee": 0,
                "row": 0,
            }
        ),
    )
    first = hearings.run_hearings_backfill(
        db, routes(), raw, now=datetime(2026, 12, 5, 15, tzinfo=UTC)
    )
    assert first is not None and first.status == "succeeded", first and first.errors
    assert count(db, "select count(*) from core.bill_events") == 0
    assert hearing(db, H21402)[0] == "scheduled"
    assert hearing(db, H21402)[2] == "Approp-Elementary & Secondary Education"
    assert hearing(db, H21402)[3] == [
        "HB 1072",
        "HB 1087",
        "HB 1244",
        "HB 1250",
        "HB 1275",
        "HB 1346",
    ]
    assert hearing(db, H21512)[0] == "scheduled"
    stored = count(db, "select count(*) from ingest.raw_objects")

    again = hearings.run_hearings_backfill(
        db, ReplayHttp({}), raw, now=datetime(2026, 12, 5, 15, tzinfo=UTC)
    )
    assert again is not None and again.status == "succeeded", again and again.errors
    assert count(db, "select count(*) from ingest.raw_objects") == stored
