"""K-510: New York Assembly public hearings (decision 0560).

The calendar, committee list, committee hearings page and notice PDFs were recorded once on
2026-12-05 from nyassembly.gov; no test calls the live source (rule 14). The notice PDFs are the
Assembly's own public hearing notices. The calendar fixtures keep real blocks from that page:
`calendar-two.html` has the Nov 30 and Dec 8, 2026 hearings, and `calendar-one.html` only Nov 30.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fast.kit import Recorded, ReplayHttp, count
from kestrel_ingest.adapters.ny_nysenate import hearings
from kestrel_ingest.adapters.ny_nysenate.hearings import (
    CALENDAR_URL,
    COMMITTEE_URL,
    HEARINGS_SOURCE,
    STORY_URL,
    parse_calendar,
    parse_committee_hearings,
    parse_committees,
)
from kestrel_ingest.adapters.ny_nysenate.parse import NY
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import save_cursor
from wa_wslws.conftest import conn as _conn  # noqa: F401  (pytest fixtures)
from wa_wslws.conftest import scratch_db  # noqa: F401  (pytest fixtures)
from wa_wslws.conftest import store as _store  # noqa: F401  (pytest fixtures)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "ny_nysenate_hearings"
NOW = datetime(2026, 12, 5, 15, 0, tzinfo=UTC)  # 10 AM in Albany
NOV30 = "ny-nysenate:hearing:story:120001"
DEC8 = "ny-nysenate:hearing:story:120000"


@pytest.fixture
def db(request: pytest.FixtureRequest) -> Any:
    return request.getfixturevalue("_conn")


@pytest.fixture
def raw(request: pytest.FixtureRequest) -> LocalRawStore:
    return request.getfixturevalue("_store")  # type: ignore[no-any-return]


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def routes(calendar: str = "calendar-two.html") -> ReplayHttp:
    return ReplayHttp(
        {
            CALENDAR_URL: Recorded(fixture(calendar), "text/html"),
            COMMITTEE_URL.format(committee="7"): Recorded(
                fixture("committee-7-hearings.html"), "text/html"
            ),
            STORY_URL.format(committee="7", story="120001"): Recorded(
                fixture("story-120001.html"), "text/html"
            ),
            "https://nyassembly.gov/write/upload/publichearing/20261120a.pdf?v=1795210259": (
                Recorded(fixture("notice-20261120a.pdf"), "application/pdf")
            ),
            STORY_URL.format(committee="22", story="120000"): Recorded(
                fixture("story-120000.html"), "text/html"
            ),
            "https://nyassembly.gov/write/upload/publichearing/20261120.pdf?v=1795209785": (
                Recorded(fixture("notice-20261120.pdf"), "application/pdf")
            ),
        }
    )


def seed(db: Any) -> None:
    ensure_state(db, "ny")
    db.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2025-2026', '2025-2026 Regular Session',"
        " 'biennium', true, '2025-01-08', '2026-12-31')",
        (NY,),
    )
    for name, key in (("Codes", "test/ny/codes"), ("Housing", "test/ny/housing")):
        db.cursor().execute(
            "insert into core.committees (jurisdiction_id, chamber_id, name, classification,"
            " source_key) values (%s, 'ny-lower', %s, 'committee', %s)",
            (NY, name, key),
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
        "select h.status, h.starts_at, h.location, c.name"
        " from core.hearings h left join core.committees c on c.id = h.committee_id"
        " where h.source_key = %s",
        (key,),
    )
    row = cur.fetchone()
    db.commit()
    return tuple(row) if row is not None else ()


# --- parse -------------------------------------------------------------------------------------


def test_the_calendar_names_the_upcoming_hearings() -> None:
    found = parse_calendar(fixture("calendar.html"), date(2026, 12, 5))
    assert [h.story_id for h in found] == ["120001", "119960", "119987", "120000", "120015"]
    first = found[0]
    assert first.source_key == NOV30
    assert first.held_on == date(2026, 11, 30)
    assert first.committee_name == "Codes"
    assert first.title == "Artificial Intelligence in Law Enforcement"


def test_a_committee_lists_its_hearings_back_to_its_first() -> None:
    committees = parse_committees(fixture("committees.html"))
    assert ("7", "Codes") in committees
    assert len(committees) > 50

    found = parse_committee_hearings(fixture("committee-7-hearings.html"), "7", "Codes")
    by_id = {h.story_id: h for h in found}
    assert by_id["120001"].held_on == date(2026, 11, 30)
    assert by_id["120001"].held is False
    assert by_id["108097"].held_on == date(2023, 11, 30)
    assert by_id["108097"].held is True  # the page links a video: the source says it happened


def test_a_notice_pdf_gives_the_time_place_and_subject() -> None:
    refs = parse_committee_hearings(fixture("committee-7-hearings.html"), "7", "Codes")
    upcoming = hearings.meeting(refs[0], fixture("notice-20261120a.pdf"))
    assert upcoming.starts_at == datetime(2026, 11, 30, 11, 0, tzinfo=hearings.ZONE)
    assert upcoming.status == "scheduled"
    assert upcoming.location == (
        "Assembly Hearing Room, 250 Broadway, 19th Floor, New York, New York 10007"
    )
    assert upcoming.title == "Artificial Intelligence in Law Enforcement"

    past_ref = [h for h in refs if h.story_id == "99294"][0]
    past = hearings.meeting(past_ref, fixture("notice-20211005.pdf"))
    assert past.starts_at == datetime(2021, 10, 14, 10, 30, tzinfo=hearings.ZONE)
    assert past.status == "held"
    assert past.session_identifier == "2021-2022"


# --- database ----------------------------------------------------------------------------------


def test_a_live_run_writes_the_hearings_and_the_second_writes_nothing(
    db: Any, raw: LocalRawStore
) -> None:
    seed(db)
    first = run(db, raw, routes())
    assert first.status == "succeeded", first.errors
    assert (
        count(
            db,
            "select count(*) from core.hearings where source_key like %s",
            "ny-nysenate:hearing:%",
        )
        == 2
    )
    assert count(db, "select count(*) from core.bill_events") == 0
    assert hearing(db, NOV30)[0] == "scheduled"
    assert hearing(db, DEC8)[0] == "scheduled"
    assert hearing(db, DEC8)[3] == "Housing"  # the committee resolver linked the stored row

    stored = count(db, "select count(*) from ingest.raw_objects")
    second = run(db, raw, routes(), NOW + timedelta(minutes=5))
    assert second.status == "succeeded", second.errors
    assert count(db, "select count(*) from core.hearings") == 2
    assert count(db, "select count(*) from ingest.raw_objects") == stored
    assert count(db, "select count(*) from core.bill_events") == 0


def test_a_dropped_future_hearing_is_cancelled_and_a_past_one_is_left_alone(
    db: Any, raw: LocalRawStore
) -> None:
    seed(db)
    run(db, raw, routes())
    assert hearing(db, DEC8)[0] == "scheduled"
    assert hearing(db, NOV30)[0] == "scheduled"

    result = run(db, raw, routes("calendar-one.html"), NOW + timedelta(minutes=5))
    assert result.status == "succeeded", result.errors
    assert hearing(db, DEC8)[0] == "cancelled"
    # The Nov 30 hearing has started; dropping it from the upcoming list changes nothing.
    assert hearing(db, NOV30)[0] == "scheduled"


def test_the_backfill_writes_no_events_and_resumes(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    save_cursor(
        db,
        HEARINGS_SOURCE,
        NY,
        Cursor({"committees": [["7", "Codes"]], "at": 0, "entry": 0}),
    )
    first = hearings.run_hearings_backfill(db, routes(), raw, now=NOW)
    assert first is not None and first.status == "succeeded", first and first.errors
    assert (
        count(
            db,
            "select count(*) from core.hearings where source_key like %s",
            "ny-nysenate:hearing:%",
        )
        == 1
    )
    assert count(db, "select count(*) from core.bill_events") == 0
    assert hearing(db, NOV30)[0] == "scheduled"

    stored = count(db, "select count(*) from ingest.raw_objects")
    again = hearings.run_hearings_backfill(db, ReplayHttp({}), raw, now=NOW)
    assert again is not None and again.status == "succeeded", again and again.errors
    assert count(db, "select count(*) from ingest.raw_objects") == stored
    assert count(db, "select count(*) from core.bill_events") == 0
