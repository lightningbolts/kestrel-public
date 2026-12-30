"""K-514: Maine committee hearings and work sessions (decision 0564).

The `getCalendarEventsRawByDayLocation` and `getCalendarEventsBills` answers for January 1 to
March 31, 2026 were recorded once on 2026-12-05 from `legislature.maine.gov/backend/breeze/data`.
No test calls the service (rule 14).
"""

from __future__ import annotations

import gzip
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fast.kit import count
from kestrel_ingest.adapters.me_legislature import hearings
from kestrel_ingest.adapters.me_legislature.hearings import HEARINGS_SOURCE, PREFIX
from kestrel_ingest.adapters.me_legislature.parse import ME
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.http import Response
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor
from wa_wslws.conftest import conn as _conn  # noqa: F401  (pytest fixtures)
from wa_wslws.conftest import scratch_db  # noqa: F401  (pytest fixtures)
from wa_wslws.conftest import store as _store  # noqa: F401  (pytest fixtures)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "me_legislature_hearings"
NOW = datetime(2026, 2, 1, 12, 0, tzinfo=UTC)  # 7 AM in Augusta
EVENTS = "events-2026-01-01_2026-03-31.json.gz"
BILLS = "bills-2026-01-01_2026-03-31.json.gz"
JUDICIARY = 96585  # Feb 10, 2026, a public hearing
CANCELLED = 96494  # Jan 26, 2026, cancelled


@pytest.fixture
def db(request: pytest.FixtureRequest) -> Any:
    return request.getfixturevalue("_conn")


@pytest.fixture
def raw(request: pytest.FixtureRequest) -> LocalRawStore:
    return request.getfixturevalue("_store")  # type: ignore[no-any-return]


def fixture(name: str) -> bytes:
    return gzip.decompress((FIXTURES / name).read_bytes())


def pick_events(ids: set[int]) -> bytes:
    return json.dumps([r for r in json.loads(fixture(EVENTS)) if r["Id"] in ids]).encode()


def pick_bills(ids: set[int]) -> bytes:
    return json.dumps([r for r in json.loads(fixture(BILLS)) if r["EventId"] in ids]).encode()


class MeReplay:
    def __init__(self, events: bytes, bills: bytes) -> None:
        self.events = events
        self.bills = bills

    def get(self, url: str, **_: Any) -> Response:
        if url.startswith(f"{hearings.BASE}/getCalendarEventsRawByDayLocation"):
            return Response(url, 200, "application/json", self.events)
        if url.startswith(f"{hearings.BASE}/getCalendarEventsBills"):
            return Response(url, 200, "application/json", self.bills)
        raise AssertionError(f"no recorded answer for {url}")


def routes(events: bytes, bills: bytes) -> MeReplay:
    return MeReplay(events, bills)


def seed(db: Any) -> None:
    ensure_state(db, "me")
    cur = db.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '132', '132nd Legislature', 'biennium',"
        " true, '2025-01-02', '2026-05-01')",
        (ME,),
    )
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = '132'", (ME,)
    )
    session = cur.fetchone()[0]
    for number in (2176, 1916):
        cur.execute(
            "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
            " base_number, identifier, title, stage, content_hash, changed_at)"
            " values (%s, %s, 'me-lower', 'LD', %s, %s, %s, 'in_committee', '\\x00', now())",
            (ME, session, number, f"LD {number}", f"Title of LD {number}"),
        )
    db.commit()


def run(
    db: Any,
    raw: LocalRawStore,
    http: MeReplay,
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


def hearing(db: Any, event_id: int) -> tuple[Any, ...]:
    cur = db.cursor()
    cur.execute(
        "select h.status, h.starts_at, c.name,"
        " array(select b.identifier from core.hearing_items i join core.bills b on b.id = i.bill_id"
        "  where i.hearing_id = h.id order by i.ordinal)"
        " from core.hearings h left join core.committees c on c.id = h.committee_id"
        " where h.source_key = %s",
        (f"{PREFIX}{event_id}",),
    )
    row = cur.fetchone()
    db.commit()
    return tuple(row) if row is not None else ()


# --- parse -------------------------------------------------------------------------------------


def test_the_calendar_names_its_meetings() -> None:
    found = hearings.parse_events(fixture(EVENTS))
    assert len(found) == 446
    judiciary = [r for r in found if r.event_id == JUDICIARY][0]
    assert judiciary.starts_at == datetime(2026, 2, 10, 13, 0, tzinfo=hearings.ZONE)
    assert judiciary.committee_name == "Judiciary"
    assert judiciary.location == "State House, Room 438"
    assert judiciary.status == "scheduled"
    cancelled = [r for r in found if r.event_id == CANCELLED][0]
    assert cancelled.status == "cancelled"
    assert cancelled.starts_at == datetime(2026, 1, 26, 10, 30, tzinfo=hearings.ZONE)


def test_the_bill_list_names_each_meetings_ds() -> None:
    bills = hearings.parse_bills(fixture(BILLS))
    assert [b.identifier for b in bills[JUDICIARY]] == ["LD 2176"]
    assert "LD 343" in [b.identifier for b in bills[96089]]


# --- database ----------------------------------------------------------------------------------


def test_a_live_run_writes_the_meeting_and_the_second_writes_nothing(
    db: Any, raw: LocalRawStore
) -> None:
    seed(db)
    http = routes(pick_events({JUDICIARY}), pick_bills({JUDICIARY}))
    first = run(db, raw, http)
    assert first.status == "succeeded", first.errors
    found = hearing(db, JUDICIARY)
    assert found[0] == "scheduled"
    assert found[1] == datetime(2026, 2, 10, 13, 0, tzinfo=hearings.ZONE)
    assert found[3] == ["LD 2176"]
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
    http = routes(pick_events({JUDICIARY}), pick_bills({JUDICIARY}))
    run(db, raw, http)
    assert hearing(db, JUDICIARY)[0] == "scheduled"
    empty = routes(b"[]", b"[]")
    result = run(db, raw, empty, NOW + timedelta(hours=1))
    assert result.status == "succeeded", result.errors
    assert hearing(db, JUDICIARY)[0] == "cancelled"


def test_a_past_meeting_is_left_alone(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    later = datetime(2026, 3, 1, 12, tzinfo=UTC)
    http = routes(pick_events({JUDICIARY}), pick_bills({JUDICIARY}))
    run(db, raw, http, later)
    assert hearing(db, JUDICIARY)[0] == "held"
    result = run(db, raw, routes(b"[]", b"[]"), later + timedelta(hours=1))
    assert result.status == "succeeded", result.errors
    assert hearing(db, JUDICIARY)[0] == "held"


def test_the_backfill_writes_no_events_links_the_bills_and_resumes(
    db: Any, raw: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(hearings, "BATCH", 1)
    seed(db)
    save_cursor(db, HEARINGS_SOURCE, ME, Cursor({"raw": {}, "months": ["2026-02"], "index": 0}))
    ids = {JUDICIARY, CANCELLED}
    http = routes(pick_events(ids), pick_bills(ids))
    later = datetime(2026, 3, 1, 12, tzinfo=UTC)
    first = run(db, raw, http, later, kind="backfill")
    assert first is not None and first.status == "succeeded", first and first.errors
    assert count(db, "select count(*) from core.bill_events") == 0
    assert count(db, "select count(*) from core.hearings") == 2
    found = hearing(db, JUDICIARY)
    assert found[0] == "held"
    assert found[3] == ["LD 2176"]
    assert hearing(db, CANCELLED)[0] == "cancelled"
    assert load_cursor(db, HEARINGS_SOURCE, ME).value["index"] == 1
    stored = count(db, "select count(*) from ingest.raw_objects")

    state = load_cursor(db, HEARINGS_SOURCE, ME).value
    state["index"] = 0
    save_cursor(db, HEARINGS_SOURCE, ME, Cursor(state))
    again = run(db, raw, http, later, kind="backfill")
    assert again is not None and again.status == "succeeded", again and again.errors
    assert count(db, "select count(*) from ingest.raw_objects") == stored
    assert count(db, "select count(*) from core.bill_events") == 0
    assert count(db, "select count(*) from core.hearings") == 2
