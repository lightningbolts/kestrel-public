"""K-514: Alaska committee meetings (decision 0564).

The BASIS `committees` answer for December 2026 (upcoming) and April 27 to May 3, 2026 (past,
with held, changed and cancelled meetings) was recorded once on 2026-12-05 from
`www.akleg.gov/publicservice/basis`. No test calls the API (rule 14).
"""

from __future__ import annotations

import gzip
import json
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fast.kit import count
from kestrel_ingest.adapters.ak_basis import basis, hearings
from kestrel_ingest.adapters.ak_basis.hearings import HEARINGS_SOURCE, PREFIX
from kestrel_ingest.adapters.ak_basis.parse import AK
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.http import Response
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor
from wa_wslws.conftest import conn as _conn  # noqa: F401  (pytest fixtures)
from wa_wslws.conftest import scratch_db  # noqa: F401  (pytest fixtures)
from wa_wslws.conftest import store as _store  # noqa: F401  (pytest fixtures)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "ak_basis_hearings"
NOW = datetime(2026, 12, 5, 15, 0, tzinfo=UTC)  # 6 AM in Juneau
BUD = "LEGISLATIVE BUDGET & AUDIT"
MAY = "meetings-2026-04-27_2026-05-03.json.gz"
DEC = "meetings-2026-12-01_2026-12-31.json.gz"


@pytest.fixture
def db(request: pytest.FixtureRequest) -> Any:
    return request.getfixturevalue("_conn")


@pytest.fixture
def raw(request: pytest.FixtureRequest) -> LocalRawStore:
    return request.getfixturevalue("_store")  # type: ignore[no-any-return]


def fixture(name: str) -> bytes:
    return gzip.decompress((FIXTURES / name).read_bytes())


class BasisReplay:
    """The API's recorded answers, by the query in its own header. A '*' answer serves any
    range (the live window, whose dates move with the test's clock)."""

    def __init__(self, routes: dict[str, bytes]) -> None:
        self.routes = routes
        self.queries: list[str] = []

    def get(self, url: str, *, headers: dict[str, str] | None = None, **_: Any) -> Response:
        headers = headers or {}
        assert headers.get(basis.VERSION_HEADER) == basis.VERSION
        query = headers[basis.QUERY_HEADER]
        self.queries.append(query)
        if "*" in self.routes:
            return Response(url, 200, "application/json", self.routes["*"])
        start = re.search(r"startdate=(\d{4}-\d{2}-\d{2})", query)
        assert start is not None, query
        key = start[1]
        if key not in self.routes:
            raise AssertionError(f"no recorded answer for {query}")
        return Response(url, 200, "application/json", self.routes[key])


def only(body: bytes, day: str) -> bytes:
    """The recorded answer with every meeting but those on `day` taken out."""
    data = json.loads(body)
    for committee in data["Basis"].get("Committees", []):
        committee["Meetings"] = [
            m for m in committee.get("Meetings") or [] if m.get("MeetingDate") == day
        ]
    return json.dumps(data).encode()


def none(body: bytes) -> bytes:
    """The recorded answer with every meeting taken out: the source's full, empty list."""
    data = json.loads(body)
    for committee in data["Basis"].get("Committees", []):
        committee["Meetings"] = []
    return json.dumps(data).encode()


def seed(db: Any) -> None:
    ensure_state(db, "ak")
    cur = db.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '34', '34th Legislature (2025-2026)', 'biennium',"
        " true, '2025-01-21', '2026-12-31')",
        (AK,),
    )
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = '34'", (AK,)
    )
    session = cur.fetchone()[0]
    for kind, number in (("HB", 387), ("HB", 237), ("SB", 187)):
        chamber = "ak-lower" if kind == "HB" else "ak-upper"
        cur.execute(
            "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
            " base_number, identifier, title, stage, content_hash, changed_at)"
            " values (%s, %s, %s, %s, %s, %s, %s, 'in_committee', '\\x00', now())",
            (AK, session, chamber, kind, number, f"{kind} {number}", f"Title of {kind} {number}"),
        )
    db.commit()


def run(
    db: Any,
    raw: LocalRawStore,
    http: BasisReplay,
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


def key_of(body: bytes, day: str, committee: str) -> str:
    refs = hearings.parse_meetings(body)
    return [r for r in refs if r.day.isoformat() == day and r.committee_name == committee][
        0
    ].source_key


# --- parse -------------------------------------------------------------------------------------


def test_the_committees_answer_names_its_meetings() -> None:
    found = hearings.parse_meetings(fixture(DEC))
    assert len(found) == 3
    jbc = [r for r in found if r.day == date(2026, 12, 7)][0]
    assert jbc.starts_at == datetime(2026, 12, 7, 14, 15, tzinfo=hearings.ZONE)
    assert jbc.committee_name == BUD
    assert jbc.chamber_id is None  # the House and Senate rows are one joint meeting
    assert jbc.location == "ADAMS 519"
    assert jbc.status == "scheduled"
    assert jbc.agenda_url == (
        "http://www.akleg.gov/basis/Meeting/Detail?Meeting=HBUD 2026-12-07 14:15:00"
    )


def test_a_past_meeting_carries_its_status_and_bills() -> None:
    found = hearings.parse_meetings(fixture(MAY))
    education = [
        r
        for r in found
        if r.day == date(2026, 4, 27)
        and r.committee_name == "EDUCATION"
        and r.chamber_id == "ak-lower"
    ][0]
    assert education.status == "held"
    assert [b.identifier for b in education.items] == ["HB 387", "HB 237", "SB 187"]
    cancelled = [
        r
        for r in found
        if r.status == "cancelled" and r.day == date(2026, 4, 27) and r.committee_name == "FINANCE"
    ][0]
    assert cancelled.chamber_id == "ak-upper"
    assert cancelled.items == ()
    assert any(r.status == "cancelled" and r.items for r in found)
    changed = [r for r in found if r.status == "changed"][0]
    assert changed.day == date(2026, 4, 27)
    assert changed.committee_name == "FINANCE"


# --- database ----------------------------------------------------------------------------------


def test_a_live_run_writes_the_meeting_and_the_second_writes_nothing(
    db: Any, raw: LocalRawStore
) -> None:
    seed(db)
    body = only(fixture(DEC), "2026-12-07")
    first = run(db, raw, BasisReplay({"*": body}))
    assert first.status == "succeeded", first.errors
    assert (
        count(db, "select count(*) from core.hearings where source_key like %s", f"{PREFIX}%") == 1
    )
    key = key_of(body, "2026-12-07", BUD)
    found = hearing(db, key)
    assert found[0] == "scheduled"
    assert found[1] == datetime(2026, 12, 7, 14, 15, tzinfo=hearings.ZONE)
    stored = count(db, "select count(*) from ingest.raw_objects")

    second = run(db, raw, BasisReplay({"*": body}), NOW + timedelta(minutes=5))
    assert second.status == "succeeded", second.errors
    assert count(db, "select count(*) from core.hearings") == 1
    assert count(db, "select count(*) from ingest.raw_objects") == stored
    assert count(db, "select count(*) from core.bill_events") == 0


def test_a_dropped_future_meeting_is_cancelled(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    body = only(fixture(DEC), "2026-12-07")
    first = run(db, raw, BasisReplay({"*": body}))
    assert first.status == "succeeded", first.errors
    key = key_of(body, "2026-12-07", BUD)
    assert hearing(db, key)[0] == "scheduled"
    result = run(db, raw, BasisReplay({"*": none(fixture(DEC))}), NOW + timedelta(hours=1))
    assert result.status == "succeeded", result.errors
    assert hearing(db, key)[0] == "cancelled"


def test_a_past_meeting_is_left_alone(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    later = datetime(2026, 12, 20, 15, tzinfo=UTC)
    body = only(fixture(DEC), "2026-12-07")
    run(db, raw, BasisReplay({"*": body}), later)
    key = key_of(body, "2026-12-07", BUD)
    assert hearing(db, key)[0] == "scheduled"
    result = run(db, raw, BasisReplay({"*": none(fixture(DEC))}), later + timedelta(hours=1))
    assert result.status == "succeeded", result.errors
    assert hearing(db, key)[0] == "scheduled"


def test_the_backfill_writes_no_events_links_the_bills_and_resumes(
    db: Any, raw: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(hearings, "BATCH", 1)
    seed(db)
    save_cursor(
        db,
        HEARINGS_SOURCE,
        AK,
        Cursor({"raw": {}, "months": ["2026-04"], "index": 0}),
    )
    http = BasisReplay({"2026-04-01": fixture(MAY)})
    first = run(db, raw, http, NOW, kind="backfill")
    assert first is not None and first.status == "succeeded", first and first.errors
    assert count(db, "select count(*) from core.bill_events") == 0
    assert count(db, "select count(*) from core.hearings") > 10
    education = key_of(fixture(MAY), "2026-04-27", "EDUCATION")
    found = hearing(db, education)
    assert found[0] == "held"
    assert found[3] == ["HB 387", "HB 237", "SB 187"]
    assert load_cursor(db, HEARINGS_SOURCE, AK).value["index"] == 1
    stored = count(db, "select count(*) from ingest.raw_objects")

    state = load_cursor(db, HEARINGS_SOURCE, AK).value
    state["index"] = 0
    save_cursor(db, HEARINGS_SOURCE, AK, Cursor(state))
    again = run(db, raw, http, NOW, kind="backfill")
    assert again is not None and again.status == "succeeded", again and again.errors
    assert count(db, "select count(*) from ingest.raw_objects") == stored
    assert count(db, "select count(*) from core.bill_events") == 0
