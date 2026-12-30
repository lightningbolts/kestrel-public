"""K-514: Arkansas committee meetings (decision 0564).

The meeting calendar for February 17 to 21, 2025 and two agenda PDFs (Senate Education on
February 17, House Agriculture on February 19) were recorded once on 2026-12-05 from
`arkleg.state.ar.us`. No test calls the site (rule 14).
"""

from __future__ import annotations

import gzip
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fast.kit import count
from kestrel_ingest.adapters.ar_arkleg import hearings
from kestrel_ingest.adapters.ar_arkleg.hearings import AR, HEARINGS_SOURCE, PREFIX
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.http import Response
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor
from wa_wslws.conftest import conn as _conn  # noqa: F401  (pytest fixtures)
from wa_wslws.conftest import scratch_db  # noqa: F401  (pytest fixtures)
from wa_wslws.conftest import store as _store  # noqa: F401  (pytest fixtures)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "ar_arkleg_hearings"
NOW = datetime(2025, 2, 18, 12, 0, tzinfo=UTC)  # 6 AM in Little Rock
SCHEDULE = "schedule-2025-02-17_2025-02-21.html.gz"
EDUCATION = "https://arkleg.state.ar.us/Home/FTPDocument?path=%2FAssembly%2FMeeting+Attachments%2F410%2F27048%2F27048.pdf"
AGRICULTURE = "https://arkleg.state.ar.us/Home/FTPDocument?path=%2FAssembly%2FMeeting+Attachments%2F870%2F27071%2F27071.pdf"


@pytest.fixture
def db(request: pytest.FixtureRequest) -> Any:
    return request.getfixturevalue("_conn")


@pytest.fixture
def raw(request: pytest.FixtureRequest) -> LocalRawStore:
    return request.getfixturevalue("_store")  # type: ignore[no-any-return]


def fixture(name: str) -> bytes:
    if name.endswith(".html.gz"):
        name = f"{name[: -len('.html.gz')]}.gz"
    elif not name.endswith(".gz"):
        name = f"{name}.gz"
    return gzip.decompress((FIXTURES / name).read_bytes())


def keep(body: bytes, picks: list[tuple[str, str]]) -> bytes:
    """The recorded calendar with only the rows of these (day, committee substring) picks: a
    live run that stops listing a future meeting, or a test that reads one past and one
    upcoming meeting."""
    text = body.decode("utf-8", "replace")
    out: list[str] = []
    day: str | None = None
    for chunk in re.split(
        r'(?=<div class="row tableSectionHeader"|<div class="row tableRow")', text
    ):
        if chunk.startswith('<div class="row tableSectionHeader"'):
            found = hearings._HEADER.search(chunk)
            if found is not None:
                day = hearings._day(found[1]).isoformat()
            out.append(chunk)
            continue
        if not chunk.startswith('<div class="row tableRow"'):
            out.append(chunk)
            continue
        cell = hearings._CELL.search(hearings._DIALOG.sub("", chunk))
        link = hearings._LINK.search(cell[1]) if cell else None
        name = hearings._committee(hearings._text(link[2]))[0] if link else ""
        if any(day == d and sub.lower() in name.lower() for d, sub in picks):
            out.append(chunk)
    return "".join(out).encode()


class ArReplay:
    """The recorded calendar for any date range the adapter asks, plus the two agenda PDFs."""

    def __init__(self, schedule: bytes, agendas: dict[str, bytes] | None = None) -> None:
        self.schedule = schedule
        self.agendas = agendas if agendas is not None else {}

    def get(self, url: str, **_: Any) -> Response:
        if url.startswith(hearings.CALENDAR):
            return Response(url, 200, "text/html", self.schedule)
        if url in self.agendas:
            return Response(url, 200, "application/pdf", self.agendas[url])
        raise AssertionError(f"no recorded answer for {url}")


def routes(body: bytes) -> ArReplay:
    return ArReplay(
        body, {EDUCATION: fixture("agenda-27048"), AGRICULTURE: fixture("agenda-27071")}
    )


def seed(db: Any) -> None:
    ensure_state(db, "ar")
    cur = db.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2025', '2025 Regular Session', 'regular',"
        " true, '2025-01-13', '2025-05-02')",
        (AR,),
    )
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = '2025'", (AR,)
    )
    session = cur.fetchone()[0]
    for kind, number in (("SB", 142), ("HB", 1413)):
        chamber = "ar-lower" if kind == "HB" else "ar-upper"
        cur.execute(
            "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
            " base_number, identifier, title, stage, content_hash, changed_at)"
            " values (%s, %s, %s, %s, %s, %s, %s, 'in_committee', '\\x00', now())",
            (AR, session, chamber, kind, number, f"{kind} {number}", f"Title of {kind} {number}"),
        )
    db.commit()


def run(
    db: Any,
    raw: LocalRawStore,
    http: ArReplay,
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
        "select h.status, h.starts_at,"
        " array(select b.identifier from core.hearing_items i join core.bills b on b.id = i.bill_id"
        "  where i.hearing_id = h.id order by i.ordinal)"
        " from core.hearings h where h.source_key = %s",
        (key,),
    )
    row = cur.fetchone()
    db.commit()
    return tuple(row) if row is not None else ()


def key_of(body: bytes, day: str, committee: str) -> str:
    refs = hearings.parse_schedule(body)
    return [r for r in refs if r.day.isoformat() == day and r.committee_name == committee][
        0
    ].source_key


# --- parse -------------------------------------------------------------------------------------


def test_the_calendar_names_its_meetings() -> None:
    found = hearings.parse_schedule(fixture(SCHEDULE))
    assert len(found) == 14
    education = [
        r
        for r in found
        if r.day == date(2025, 2, 17)
        and r.committee_name == "EDUCATION COMMITTEE"
        and r.chamber_id == "ar-upper"
    ][0]
    assert education.starts_at == datetime(2025, 2, 17, 10, 0, tzinfo=hearings.ZONE)
    assert education.location == "Room 207"
    assert education.status == "scheduled"
    assert education.agenda_url == EDUCATION
    cancelled = [r for r in found if r.status == "cancelled"][0]
    assert cancelled.day == date(2025, 2, 18)
    assert cancelled.committee_name == "STATE AGENCIES & GOVT'L AFFAIRS"


def test_an_agenda_names_the_bills_and_its_revision() -> None:
    items, revised = hearings.parse_agenda(fixture("agenda-27048"))
    assert revised is True
    identifiers = [b.identifier for b in items]
    assert "SB 142" in identifiers
    assert "SB 215" in identifiers
    assert "SB 138" in identifiers


# --- database ----------------------------------------------------------------------------------


def test_a_live_run_writes_the_meetings_and_the_second_writes_nothing(
    db: Any, raw: LocalRawStore
) -> None:
    seed(db)
    body = keep(
        fixture(SCHEDULE),
        [("2025-02-17", "EDUCATION COMMITTEE"), ("2025-02-19", "AGRICULTURE")],
    )
    first = run(db, raw, routes(body))
    assert first.status == "succeeded", first.errors
    assert (
        count(db, "select count(*) from core.hearings where source_key like %s", f"{PREFIX}%") == 2
    )
    education = key_of(body, "2025-02-17", "EDUCATION COMMITTEE")
    found = hearing(db, education)
    assert found[0] == "changed"  # the agenda says it was revised
    assert found[1] == datetime(2025, 2, 17, 10, 0, tzinfo=hearings.ZONE)
    assert "SB 142" in found[2]
    agriculture = key_of(body, "2025-02-19", "AGRICULTURE, FORESTRY & ECONOMIC DEVELOPMENT")
    assert hearing(db, agriculture)[0] == "scheduled"
    assert "HB 1413" in hearing(db, agriculture)[2]
    stored = count(db, "select count(*) from ingest.raw_objects")
    events = count(db, "select count(*) from core.bill_events")
    assert events > 0  # a live meeting with a bill tells that bill

    second = run(db, raw, routes(body), NOW + timedelta(minutes=5))
    assert second.status == "succeeded", second.errors
    assert count(db, "select count(*) from core.hearings") == 2
    assert count(db, "select count(*) from ingest.raw_objects") == stored
    assert count(db, "select count(*) from core.bill_events") == events


def test_a_dropped_future_meeting_is_cancelled(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    both = keep(
        fixture(SCHEDULE),
        [("2025-02-17", "EDUCATION COMMITTEE"), ("2025-02-19", "AGRICULTURE")],
    )
    first = run(db, raw, routes(both))
    assert first.status == "succeeded", first.errors
    agriculture = key_of(both, "2025-02-19", "AGRICULTURE, FORESTRY & ECONOMIC DEVELOPMENT")
    assert hearing(db, agriculture)[0] == "scheduled"
    only_past = keep(fixture(SCHEDULE), [("2025-02-17", "EDUCATION COMMITTEE")])
    result = run(db, raw, routes(only_past), NOW + timedelta(hours=1))
    assert result.status == "succeeded", result.errors
    assert hearing(db, agriculture)[0] == "cancelled"


def test_a_past_meeting_is_left_alone(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    later = datetime(2025, 2, 25, 12, tzinfo=UTC)
    both = keep(
        fixture(SCHEDULE),
        [("2025-02-17", "EDUCATION COMMITTEE"), ("2025-02-19", "AGRICULTURE")],
    )
    run(db, raw, routes(both), later)
    agriculture = key_of(both, "2025-02-19", "AGRICULTURE, FORESTRY & ECONOMIC DEVELOPMENT")
    assert hearing(db, agriculture)[0] == "held"
    only_past = keep(fixture(SCHEDULE), [("2025-02-17", "EDUCATION COMMITTEE")])
    result = run(db, raw, routes(only_past), later + timedelta(hours=1))
    assert result.status == "succeeded", result.errors
    assert hearing(db, agriculture)[0] == "held"


def test_the_backfill_writes_no_events_links_the_bills_and_resumes(
    db: Any, raw: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(hearings, "BATCH", 1)
    seed(db)
    save_cursor(db, HEARINGS_SOURCE, AR, Cursor({"raw": {}, "next": "2025-02-17"}))
    body = keep(
        fixture(SCHEDULE),
        [("2025-02-17", "EDUCATION COMMITTEE"), ("2025-02-19", "AGRICULTURE")],
    )
    http = routes(body)
    first = run(db, raw, http, NOW, kind="backfill")
    assert first is not None and first.status == "succeeded", first and first.errors
    assert count(db, "select count(*) from core.bill_events") == 0
    assert count(db, "select count(*) from core.hearings") == 2
    education = key_of(body, "2025-02-17", "EDUCATION COMMITTEE")
    assert "SB 142" in hearing(db, education)[2]
    assert load_cursor(db, HEARINGS_SOURCE, AR).value["next"] == "2025-02-24"
    stored = count(db, "select count(*) from ingest.raw_objects")

    state = load_cursor(db, HEARINGS_SOURCE, AR).value
    state["next"] = "2025-02-17"
    save_cursor(db, HEARINGS_SOURCE, AR, Cursor(state))
    again = run(db, raw, http, NOW, kind="backfill")
    assert again is not None and again.status == "succeeded", again and again.errors
    assert count(db, "select count(*) from ingest.raw_objects") == stored
    assert count(db, "select count(*) from core.bill_events") == 0
    assert count(db, "select count(*) from core.hearings") == 2
