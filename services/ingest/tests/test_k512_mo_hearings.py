"""K-512: Missouri committee hearings (decision 0562).

The House's `271-UpcomingHearingList.XML` and the Senate's `hrings.htm` were recorded once on
2026-12-05: two joint committees, December 9 and 10, 2026. No test calls the live sites (rule
14). Missouri keeps no past hearing schedule; the backfill stores what is still posted and is
therefore a one-pass silent run.
"""

from __future__ import annotations

import gzip
import xml.etree.ElementTree as ET
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fast.kit import Recorded, ReplayHttp, count
from kestrel_ingest.adapters.mo_legislature import hearings
from kestrel_ingest.adapters.mo_legislature.hearings import PREFIX
from kestrel_ingest.adapters.mo_legislature.parse import MO
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from wa_wslws.conftest import conn as _conn  # noqa: F401  (pytest fixtures)
from wa_wslws.conftest import scratch_db  # noqa: F401  (pytest fixtures)
from wa_wslws.conftest import store as _store  # noqa: F401  (pytest fixtures)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "mo_legislature_hearings"
NOW = datetime(2026, 12, 5, 15, 0, tzinfo=UTC)  # 9 AM in Jefferson City
HOUSE_URL = "https://documents.house.mo.gov/xml/271-UpcomingHearingList.XML"
SENATE_URL = hearings.SENATE
DROP = "Joint Committee on Public Employee Retirement"


@pytest.fixture
def db(request: pytest.FixtureRequest) -> Any:
    return request.getfixturevalue("_conn")


@pytest.fixture
def raw(request: pytest.FixtureRequest) -> LocalRawStore:
    return request.getfixturevalue("_store")  # type: ignore[no-any-return]


def fixture(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.gz").read_bytes())


def routes(house: bytes | None = None, senate: bytes | None = None) -> ReplayHttp:
    return ReplayHttp(
        {
            HOUSE_URL: Recorded(
                fixture("house.xml") if house is None else house, "application/xml"
            ),
            SENATE_URL: Recorded(fixture("senate.html") if senate is None else senate, "text/html"),
        }
    )


def drop_house(body: bytes, committee: str) -> bytes:
    root = ET.fromstring(body)
    for h in list(root.iter("HearingInfo")):
        if " ".join((h.findtext("CommitteeName") or "").split()) == committee:
            root.remove(h)
    return ET.tostring(root)


def drop_senate(body: bytes, committee: str) -> bytes:
    text = body.decode("utf-8", "replace")
    starts = [m.start() for m in hearings._SENATE_ENTRY.finditer(text)]
    for i, start in enumerate(starts):
        end = starts[i + 1] if i + 1 < len(starts) else len(text)
        if committee in text[start:end]:
            return (text[:start] + text[end:]).encode()
    return body


def seed(db: Any) -> None:
    ensure_state(db, "mo")
    cur = db.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2027', '2027 Regular Session', 'regular', true,"
        " '2027-01-06', '2027-05-30') on conflict do nothing",
        (MO,),
    )
    db.commit()


def run(
    db: Any,
    raw: LocalRawStore,
    http: ReplayHttp,
    now: datetime = NOW,
    kind: str = "live",
) -> Any:
    today = now.astimezone(hearings.ZONE).date()
    return hearings.run_cycle(
        db,
        http,
        raw,
        kind=kind,  # type: ignore[arg-type]
        now=now,
        today=today,
    )


def hearing(db: Any, key: str) -> tuple[Any, ...]:
    cur = db.cursor()
    cur.execute(
        "select h.status, h.starts_at, c.name from core.hearings h"
        " left join core.committees c on c.id = h.committee_id where h.source_key = %s",
        (key,),
    )
    row = cur.fetchone()
    db.commit()
    return tuple(row) if row is not None else ()


# --- parse -------------------------------------------------------------------------------------


def test_the_house_list_names_its_hearings() -> None:
    found = hearings.parse_house(fixture("house.xml"))
    assert len(found) == 2
    first = found[0]
    assert first.committee == DROP
    assert first.chamber_id is None
    assert first.starts_at == datetime(2026, 12, 9, 11, 0, tzinfo=hearings.ZONE)
    assert first.location == "Joint Hearing Room (117)"
    assert first.status == "scheduled"
    assert first.source_key == f"{PREFIX}house:11762"


def test_the_senate_page_names_its_hearings_and_amended_ones() -> None:
    found = hearings.parse_senate(fixture("senate.html"), NOW.date())
    assert len(found) == 2
    first = found[0]
    assert first.committee == DROP
    assert first.chamber_id is None
    assert first.starts_at == datetime(2026, 12, 9, 11, 0, tzinfo=hearings.ZONE)
    assert first.status == "changed"


def test_a_joint_meeting_on_both_pages_is_one_row() -> None:
    found = hearings._dedupe(
        hearings.parse_house(fixture("house.xml"))
        + hearings.parse_senate(fixture("senate.html"), NOW.date())
    )
    assert len(found) == 2
    assert found[0].chamber == "house"
    assert found[0].status == "changed"


# --- database ----------------------------------------------------------------------------------


def test_a_live_run_writes_two_meetings_and_the_second_writes_nothing(
    db: Any, raw: LocalRawStore
) -> None:
    seed(db)
    first = run(db, raw, routes())
    assert first.status == "succeeded", first.errors
    assert (
        count(db, "select count(*) from core.hearings where source_key like %s", f"{PREFIX}%") == 2
    )
    key = f"{PREFIX}house:11762"
    assert hearing(db, key)[0] == "changed"
    assert hearing(db, key)[1] == datetime(2026, 12, 9, 11, 0, tzinfo=hearings.ZONE)
    stored = count(db, "select count(*) from ingest.raw_objects")

    second = run(db, raw, routes(), NOW + timedelta(minutes=5))
    assert second.status == "succeeded", second.errors
    assert count(db, "select count(*) from core.hearings") == 2
    assert count(db, "select count(*) from ingest.raw_objects") == stored
    assert count(db, "select count(*) from core.bill_events") == 0


def test_a_dropped_future_meeting_is_cancelled(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    run(db, raw, routes())
    key = f"{PREFIX}house:11762"
    assert hearing(db, key)[0] == "changed"
    result = run(
        db,
        raw,
        routes(
            drop_house(fixture("house.xml"), DROP),
            drop_senate(fixture("senate.html"), DROP),
        ),
        NOW + timedelta(hours=1),
    )
    assert result.status == "succeeded", result.errors
    assert hearing(db, key)[0] == "cancelled"


def test_a_past_meeting_is_left_alone(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    later = datetime(2026, 12, 15, 15, tzinfo=UTC)
    run(db, raw, routes(), later)
    key = f"{PREFIX}house:11762"
    assert hearing(db, key)[0] == "changed"
    result = run(
        db,
        raw,
        routes(
            drop_house(fixture("house.xml"), DROP),
            drop_senate(fixture("senate.html"), DROP),
        ),
        later + timedelta(hours=1),
    )
    assert result.status == "succeeded", result.errors
    assert hearing(db, key)[0] == "changed"


def test_the_backfill_writes_no_events_and_runs_once(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    first = run(db, raw, routes(), NOW, kind="backfill")
    assert first is not None and first.status == "succeeded", first and first.errors
    assert count(db, "select count(*) from core.bill_events") == 0
    assert count(db, "select count(*) from core.hearings") == 2
    stored = count(db, "select count(*) from ingest.raw_objects")

    again = run(db, raw, ReplayHttp({}), NOW, kind="backfill")
    assert again is not None and again.status == "succeeded", again and again.errors
    assert count(db, "select count(*) from ingest.raw_objects") == stored
    assert count(db, "select count(*) from core.bill_events") == 0
