"""K-512: Kentucky committee meetings (decision 0562).

The calendar, committee list, committee detail, meeting-materials and agenda PDF were recorded
once on 2026-12-05 from `apps.legislature.ky.gov` and `legislature.ky.gov`: the week of
December 7, 2026, the House standing committee list, the House Appropriations & Revenue detail
(materials 81), its materials page back to 2025, and the April 15, 2026 agenda naming SB 197. No
test calls the live sites (rule 14).
"""

from __future__ import annotations

import gzip
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fast.kit import Recorded, ReplayHttp, count
from kestrel_ingest.adapters.ky_lrc import hearings
from kestrel_ingest.adapters.ky_lrc.hearings import HEARINGS_SOURCE, PREFIX
from kestrel_ingest.adapters.ky_lrc.parse import KY
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor
from wa_wslws.conftest import conn as _conn  # noqa: F401  (pytest fixtures)
from wa_wslws.conftest import scratch_db  # noqa: F401  (pytest fixtures)
from wa_wslws.conftest import store as _store  # noqa: F401  (pytest fixtures)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "ky_lrc_hearings"
NOW = datetime(2026, 12, 5, 15, 0, tzinfo=UTC)  # Saturday; the calendar is the week of Dec 7
MATERIALS = "https://apps.legislature.ky.gov/CommitteeDocuments/81"
AGENDA = (
    "https://apps.legislature.ky.gov/CommitteeDocuments/81/44280/"
    "House%20A%26R%20Agenda%204-15-2026.pdf"
)


@pytest.fixture
def db(request: pytest.FixtureRequest) -> Any:
    return request.getfixturevalue("_conn")


@pytest.fixture
def raw(request: pytest.FixtureRequest) -> LocalRawStore:
    return request.getfixturevalue("_store")  # type: ignore[no-any-return]


def fixture(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.gz").read_bytes())


def routes() -> ReplayHttp:
    return ReplayHttp(
        {
            hearings.CALENDAR: Recorded(fixture("calendar.html"), "text/html"),
            MATERIALS: Recorded(fixture("materials-81.html"), "text/html"),
            AGENDA: Recorded(fixture("agenda-a-r-2026-04-15.pdf"), "application/pdf"),
        }
    )


def seed(db: Any) -> None:
    ensure_state(db, "ky")
    cur = db.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2026RS', '2026 Regular Session', 'regular',"
        " true, '2026-01-06', '2026-04-15')",
        (KY,),
    )
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = '2026RS'",
        (KY,),
    )
    session = cur.fetchone()[0]
    cur.execute(
        "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
        " base_number, identifier, title, stage, content_hash, changed_at)"
        " values (%s, %s, 'ky-upper', 'SB', 197, 'SB 197', 'An Act relating to economic"
        " development', 'in_committee', '\\x00', now())",
        (KY, session),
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


def without(body: bytes, committee: str) -> bytes:
    """The real calendar with one meeting's block taken out, as K-510's tests trim a list."""
    text = body.decode("utf-8", "replace")
    text = re.sub(
        r'<div class="TimeAndLocation">.*?</div>\s*<div class="CommitteeName">.*?</div>.*?'
        r'(?=<div class="TimeAndLocation">|<div class="hrReplacement">'
        r'|<div class="DateHeading">|$)',
        lambda m: "" if committee in m.group(0) else m.group(0),
        text,
        flags=re.S | re.I,
    )
    return text.encode()


# --- parse -------------------------------------------------------------------------------------


def test_the_calendar_names_its_meetings_and_times() -> None:
    found = hearings.parse_calendar(fixture("calendar.html"))
    assert len(found) == 4
    first = found[0]
    assert first.committee == "GOVERNMENT CONTRACT REVIEW COMMITTEE"
    assert first.day == date(2026, 12, 10)
    assert first.starts_at == datetime(2026, 12, 10, 9, 0, tzinfo=hearings.ZONE)
    assert first.location == "Annex Room 131"
    assert first.chamber_id is None
    assert first.status == "scheduled"


def test_a_committee_detail_names_its_chamber_and_materials() -> None:
    name, chamber, materials = hearings.parse_detail(fixture("detail-84.html"))
    assert name == "Appropriations & Revenue"
    assert chamber == "ky-lower"
    assert materials == MATERIALS


def test_the_materials_page_lists_its_agendas() -> None:
    rows = hearings.parse_materials(fixture("materials-81.html"), MATERIALS)
    assert rows[0] == (date(2026, 4, 15), AGENDA)
    assert len(rows) >= 8


def test_an_agenda_pdf_names_its_bills_and_room() -> None:
    at, _, room, bills = hearings.agenda_detail(fixture("agenda-a-r-2026-04-15.pdf"))
    assert room == "Annex Room 129"
    assert [b.identifier for b in bills] == ["SB 197"]


# --- database ----------------------------------------------------------------------------------


def test_a_live_run_writes_the_meetings_and_the_second_writes_nothing(
    db: Any, raw: LocalRawStore
) -> None:
    seed(db)
    first = run(db, raw, routes())
    assert first.status == "succeeded", first.errors
    found = hearings.parse_calendar(fixture("calendar.html"))
    assert (
        count(db, "select count(*) from core.hearings where source_key like %s", f"{PREFIX}%") == 4
    )
    key = found[0].source_key
    assert hearing(db, key)[0] == "scheduled"
    assert hearing(db, key)[1] == datetime(2026, 12, 10, 9, 0, tzinfo=hearings.ZONE)
    stored = count(db, "select count(*) from ingest.raw_objects")

    second = run(db, raw, routes(), NOW + timedelta(minutes=5))
    assert second.status == "succeeded", second.errors
    assert count(db, "select count(*) from core.hearings") == 4
    assert count(db, "select count(*) from ingest.raw_objects") == stored
    assert count(db, "select count(*) from core.bill_events") == 0


def test_a_dropped_future_meeting_is_cancelled(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    first = run(db, raw, routes())
    assert first.status == "succeeded", first.errors
    found = hearings.parse_calendar(fixture("calendar.html"))
    key = found[0].source_key
    assert hearing(db, key)[0] == "scheduled"
    http = ReplayHttp(
        {
            hearings.CALENDAR: Recorded(
                without(fixture("calendar.html"), found[0].committee), "text/html"
            )
        }
    )
    result = run(db, raw, http, NOW + timedelta(hours=1))
    assert result.status == "succeeded", result.errors
    assert hearing(db, key)[0] == "cancelled"


def test_a_past_meeting_is_left_alone(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    later = datetime(2026, 12, 15, 15, tzinfo=UTC)
    run(db, raw, routes(), later)
    found = hearings.parse_calendar(fixture("calendar.html"))
    key = found[0].source_key
    assert hearing(db, key)[0] == "scheduled"
    http = ReplayHttp(
        {
            hearings.CALENDAR: Recorded(
                without(fixture("calendar.html"), found[0].committee), "text/html"
            )
        }
    )
    result = run(db, raw, http, later + timedelta(hours=1))
    assert result.status == "succeeded", result.errors
    assert hearing(db, key)[0] == "scheduled"


def test_the_backfill_writes_no_events_links_the_bill_and_resumes(
    db: Any, raw: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(hearings, "BATCH", 1)
    seed(db)
    save_cursor(
        db,
        HEARINGS_SOURCE,
        KY,
        Cursor(
            {
                "committees": [
                    {
                        "name": "Appropriations & Revenue",
                        "chamber": "ky-lower",
                        "materials": MATERIALS,
                        "rsn": "84",
                    }
                ],
                "index": 0,
            }
        ),
    )
    first = run(db, raw, routes(), NOW, kind="backfill")
    assert first is not None and first.status == "succeeded", first and first.errors
    assert count(db, "select count(*) from core.bill_events") == 0
    assert count(db, "select count(*) from core.hearings") == 1
    key = f"{PREFIX}2026-04-13:"
    cur = db.cursor()
    cur.execute(
        "select source_key, status from core.hearings where source_key like %s", (f"{key}%",)
    )
    stored_key, status = cur.fetchone()
    db.commit()
    assert status == "held"
    assert hearing(db, str(stored_key))[3] == ["SB 197"]
    assert load_cursor(db, HEARINGS_SOURCE, KY).value["row"] == 1
    stored = count(db, "select count(*) from ingest.raw_objects")

    state = load_cursor(db, HEARINGS_SOURCE, KY).value
    state["row"] = 0
    save_cursor(db, HEARINGS_SOURCE, KY, Cursor(state))
    again = run(db, raw, routes(), NOW, kind="backfill")
    assert again is not None and again.status == "succeeded", again and again.errors
    assert count(db, "select count(*) from ingest.raw_objects") == stored
    assert count(db, "select count(*) from core.bill_events") == 0
