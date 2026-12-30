"""K-514: Delaware committee meetings (decision 0564).

The upcoming grid (empty out of session), the 153rd General Assembly's committee list, House
Administration's minutes and the January 22, 2025 meeting's agenda were recorded once on
2026-12-05 from `legis.delaware.gov`. No test calls the site (rule 14). The source has no
upcoming meeting in December 2026, so a live test builds one row from the grid's own fields.
"""

from __future__ import annotations

import gzip
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fast.kit import count
from kestrel_ingest.adapters.de_legis import hearings
from kestrel_ingest.adapters.de_legis.hearings import HEARINGS_SOURCE, PREFIX
from kestrel_ingest.adapters.de_legis.parse import DE
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.http import Response
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor
from wa_wslws.conftest import conn as _conn  # noqa: F401  (pytest fixtures)
from wa_wslws.conftest import scratch_db  # noqa: F401  (pytest fixtures)
from wa_wslws.conftest import store as _store  # noqa: F401  (pytest fixtures)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "de_legis_hearings"
NOW = datetime(2025, 1, 22, 12, 0, tzinfo=UTC)  # 7 AM in Dover
MEETING = 33470  # House Administration, January 22, 2025, 3 PM
ITEMS_URL = hearings.items_url(MEETING)
MINUTES_URL = hearings.minutes_url(623)


@pytest.fixture
def db(request: pytest.FixtureRequest) -> Any:
    return request.getfixturevalue("_conn")


@pytest.fixture
def raw(request: pytest.FixtureRequest) -> LocalRawStore:
    return request.getfixturevalue("_store")  # type: ignore[no-any-return]


def fixture(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.gz").read_bytes())


def only_minutes(ids: set[int]) -> bytes:
    data = json.loads(fixture("minutes-623"))
    data["Data"] = [r for r in data["Data"] if r["CommitteeMeetingId"] in ids]
    return json.dumps(data).encode()


def upcoming(
    *, status: int = 1, revision: int | None = None, when: str = "/Date(1737576000000)/"
) -> bytes:
    """One upcoming row, from the grid's own fields and the real meeting's date and committee."""
    row = {
        "CommitteeMeetingId": MEETING,
        "CommitteeId": 623,
        "MeetingDateTime": when,
        "CommitteeMeetingStatusId": status,
        "CommitteeMeetingStatusName": "Canceled" if status == 2 else "Scheduled",
        "CommitteeName": "Administration",
        "CommitteeTypeId": 2,
        "CommitteeTypeName": "House",
        "AssemblyId": 153,
        "AddressAliasNickname": "Legislative Hall",
        "RevisionNumber": revision,
        "SharedWithCommitteeName": None,
    }
    return json.dumps({"Data": [row], "Total": 1, "Errors": None}).encode()


class DeReplay:
    def __init__(self, upcoming_body: bytes, minutes_body: bytes | None, items_body: bytes) -> None:
        self.upcoming = upcoming_body
        self.minutes = minutes_body
        self.items = items_body

    def post(self, url: str, body: bytes, content_type: str) -> Response:
        if url == hearings.UPCOMING:
            return Response(url, 200, "application/json", self.upcoming)
        if url == MINUTES_URL and self.minutes is not None:
            return Response(url, 200, "application/json", self.minutes)
        if url == ITEMS_URL:
            return Response(url, 200, "application/json", self.items)
        raise AssertionError(f"no recorded answer for {url}")


def routes(*, live: bool = True, minutes_body: bytes | None = None) -> DeReplay:
    return DeReplay(
        upcoming() if live else fixture("upcoming"),
        minutes_body,
        fixture("items-33470"),
    )


def seed(db: Any) -> None:
    ensure_state(db, "de")
    cur = db.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '153', '153rd General Assembly', 'biennium',"
        " true, '2024-11-06', '2026-11-04')",
        (DE,),
    )
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = '153'", (DE,)
    )
    session = cur.fetchone()[0]
    for number in (6, 24):
        cur.execute(
            "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
            " base_number, identifier, title, stage, content_hash, changed_at)"
            " values (%s, %s, 'de-lower', 'HB', %s, %s, %s, 'in_committee', '\\x00', now())",
            (DE, session, number, f"HB {number}", f"Title of HB {number}"),
        )
    db.commit()


def run(
    db: Any,
    raw: LocalRawStore,
    http: DeReplay,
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


def hearing(db: Any, meeting: int = MEETING) -> tuple[Any, ...]:
    cur = db.cursor()
    cur.execute(
        "select h.status, h.starts_at,"
        " array(select b.identifier from core.hearing_items i join core.bills b on b.id = i.bill_id"
        "  where i.hearing_id = h.id order by i.ordinal)"
        " from core.hearings h where h.source_key = %s",
        (f"{PREFIX}{meeting}",),
    )
    row = cur.fetchone()
    db.commit()
    return tuple(row) if row is not None else ()


# --- parse -------------------------------------------------------------------------------------


def test_the_committee_list_names_those_with_minutes() -> None:
    found = hearings.parse_committees(fixture("committees-153"), 153)
    assert len(found) == 45
    assert found[0] == {
        "id": 623,
        "name": "Administration",
        "chamber": "de-lower",
        "assembly": 153,
    }


def test_the_minutes_name_the_meetings() -> None:
    found = hearings.parse_minutes(fixture("minutes-623"))
    assert len(found) == 13
    assert found[0]["id"] == MEETING
    assert found[0]["starts_at"] == datetime(2025, 1, 22, 15, 0, tzinfo=hearings.ZONE)
    assert found[0]["committee"] == "Administration"


def test_an_agenda_names_its_bills() -> None:
    assert [b.identifier for b in hearings.parse_items(fixture("items-33470"))] == [
        "HB 6",
        "HB 24",
        "HB 25",
        "HB 33",
    ]


def test_the_upcoming_grid_is_empty_out_of_session() -> None:
    assert hearings.parse_upcoming(fixture("upcoming")) == []


def test_an_upcoming_row_carries_its_status_and_revision() -> None:
    found = hearings.parse_upcoming(upcoming(status=2))
    assert found[0].status == "cancelled"
    changed = hearings.parse_upcoming(upcoming(revision=1))
    assert changed[0].status == "changed"
    scheduled = hearings.parse_upcoming(upcoming())
    assert scheduled[0].status == "scheduled"
    assert scheduled[0].starts_at == datetime(2025, 1, 22, 15, 0, tzinfo=hearings.ZONE)
    assert scheduled[0].chamber_id == "de-lower"


# --- database ----------------------------------------------------------------------------------


def test_a_live_run_writes_the_meeting_and_the_second_writes_nothing(
    db: Any, raw: LocalRawStore
) -> None:
    seed(db)
    http = routes(minutes_body=None)
    first = run(db, raw, http)
    assert first.status == "succeeded", first.errors
    found = hearing(db)
    assert found[0] == "scheduled"
    assert found[1] == datetime(2025, 1, 22, 15, 0, tzinfo=hearings.ZONE)
    assert found[2] == ["HB 6", "HB 24"]
    stored = count(db, "select count(*) from ingest.raw_objects")
    events = count(db, "select count(*) from core.bill_events")
    assert events > 0

    second = run(db, raw, http, NOW + timedelta(minutes=5))
    assert second.status == "succeeded", second.errors
    assert count(db, "select count(*) from core.hearings") == 1
    assert count(db, "select count(*) from ingest.raw_objects") == stored
    assert count(db, "select count(*) from core.bill_events") == events


def test_a_dropped_future_meeting_is_cancelled(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    run(db, raw, routes(minutes_body=None))
    assert hearing(db)[0] == "scheduled"
    empty = DeReplay(fixture("upcoming"), None, fixture("items-33470"))
    result = run(db, raw, empty, NOW + timedelta(hours=1))
    assert result.status == "succeeded", result.errors
    assert hearing(db)[0] == "cancelled"


def test_a_past_meeting_is_left_alone(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    later = datetime(2025, 2, 1, 12, tzinfo=UTC)
    run(db, raw, routes(minutes_body=None), later)
    # The upcoming list never says a meeting was held; a past one keeps that status, but the
    # cancel step must not touch it.
    assert hearing(db)[0] == "scheduled"
    result = run(db, raw, DeReplay(fixture("upcoming"), None, fixture("items-33470")), later)
    assert result.status == "succeeded", result.errors
    assert hearing(db)[0] == "scheduled"


def test_the_backfill_writes_no_events_links_the_bills_and_resumes(
    db: Any, raw: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(hearings, "BATCH", 1)
    seed(db)
    save_cursor(
        db,
        HEARINGS_SOURCE,
        DE,
        Cursor(
            {
                "raw": {},
                "committees": [
                    {"id": 623, "name": "Administration", "chamber": "de-lower", "assembly": 153}
                ],
                "index": 0,
            }
        ),
    )
    http = DeReplay(fixture("upcoming"), only_minutes({MEETING}), fixture("items-33470"))
    later = datetime(2025, 2, 1, 12, tzinfo=UTC)
    first = run(db, raw, http, later, kind="backfill")
    assert first is not None and first.status == "succeeded", first and first.errors
    assert count(db, "select count(*) from core.bill_events") == 0
    found = hearing(db)
    assert found[0] == "held"
    assert found[2] == ["HB 6", "HB 24"]
    assert load_cursor(db, HEARINGS_SOURCE, DE).value["index"] == 1
    stored = count(db, "select count(*) from ingest.raw_objects")

    state = load_cursor(db, HEARINGS_SOURCE, DE).value
    state["index"] = 0
    save_cursor(db, HEARINGS_SOURCE, DE, Cursor(state))
    again = run(db, raw, http, later, kind="backfill")
    assert again is not None and again.status == "succeeded", again and again.errors
    assert count(db, "select count(*) from ingest.raw_objects") == stored
    assert count(db, "select count(*) from core.bill_events") == 0
    assert count(db, "select count(*) from core.hearings") == 1
