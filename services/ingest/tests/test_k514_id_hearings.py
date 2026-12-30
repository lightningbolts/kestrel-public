"""K-514: Idaho committee agendas (decision 0564).

The 2026 standing-committee index, the House Judiciary, Rules and Administration page, and its
January 15, February 3 and April 1, 2026 agenda PDFs were recorded once on 2026-12-05 from
`legislature.idaho.gov`. No test calls the site (rule 14).
"""

from __future__ import annotations

import gzip
import re
from collections import Counter
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from typing import Any

import pytest
from fast.kit import count
from kestrel_ingest.adapters.id_legislature import hearings
from kestrel_ingest.adapters.id_legislature.hearings import HEARINGS_SOURCE, PREFIX
from kestrel_ingest.adapters.id_legislature.parse import ID
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.http import Response
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor
from wa_wslws.conftest import conn as _conn  # noqa: F401  (pytest fixtures)
from wa_wslws.conftest import scratch_db  # noqa: F401  (pytest fixtures)
from wa_wslws.conftest import store as _store  # noqa: F401  (pytest fixtures)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "id_legislature_hearings"
NOW = datetime(2026, 1, 20, 12, 0, tzinfo=UTC)  # 5 AM in Boise
INDEX_URL = hearings.index_url(2026)
COMMITTEE_URL = "https://legislature.idaho.gov/sessioninfo/2026/standingcommittees/HJUD/"
NAME = "House Judiciary, Rules and Administration"
BASE = "https://legislature.idaho.gov/wp-content/uploads/sessioninfo/2026/standingcommittees/"
PAST = "260115_hjud_0130PM-Agenda.pdf"
FUTURE = "260203_hjud_0130PM-Agenda.pdf"
CANCELLED = "260401_hjud_mtg_cancel-Agenda.pdf"


@pytest.fixture
def db(request: pytest.FixtureRequest) -> Any:
    return request.getfixturevalue("_conn")


@pytest.fixture
def raw(request: pytest.FixtureRequest) -> LocalRawStore:
    return request.getfixturevalue("_store")  # type: ignore[no-any-return]


def fixture(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.gz").read_bytes())


def only_committee(body: bytes, code: str = "HJUD") -> bytes:
    links = re.findall(r'href="([^"]*standingcommittees/[^"]+/)"', body.decode("utf-8", "replace"))
    chosen = [url for url in links if url.rstrip("/").endswith(f"/{code}")]
    return "".join(f'<a href="{url}">{code}</a>' for url in chosen).encode()


def keep_agendas(body: bytes, names: list[str]) -> bytes:
    text = body.decode("utf-8", "replace")
    title = re.search(r"<title>.*?</title>", text, re.S)
    links = re.findall(r'href="([^"]+-Agenda\.pdf)"', text, re.I)
    chosen = [url for url in links if any(name in url for name in names)]
    return (
        (title.group(0) if title else "") + "".join(f'<a href="{url}">Agenda</a>' for url in chosen)
    ).encode()


class IdReplay:
    def __init__(self, committee: bytes) -> None:
        self.committee = committee

    def get(self, url: str, **_: Any) -> Response:
        if url == INDEX_URL:
            return Response(url, 200, "text/html", only_committee(fixture("index-2026")))
        if url == COMMITTEE_URL:
            return Response(url, 200, "text/html", self.committee)
        for name in (PAST, FUTURE, CANCELLED):
            if url == BASE + name:
                return Response(url, 200, "application/pdf", fixture(f"agenda-{name[:-4]}"))
        raise AssertionError(f"no recorded answer for {url}")


def seed(db: Any) -> None:
    ensure_state(db, "id")
    cur = db.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2026', '2026 Regular Session', 'regular',"
        " true, '2026-01-12', '2026-03-27')",
        (ID,),
    )
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = '2026'", (ID,)
    )
    session = cur.fetchone()[0]
    cur.execute(
        "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
        " base_number, identifier, title, stage, content_hash, changed_at)"
        " values (%s, %s, 'id-lower', 'H', 525, 'H 525', 'Title of H 525', 'in_committee',"
        " '\\x00', now())",
        (ID, session),
    )
    db.commit()


def run(
    db: Any,
    raw: LocalRawStore,
    http: IdReplay,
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


def hearing(db: Any, ref: hearings.HearingRef) -> tuple[Any, ...]:
    cur = db.cursor()
    cur.execute(
        "select h.status, h.starts_at,"
        " array(select b.identifier from core.hearing_items i join core.bills b on b.id = i.bill_id"
        "  where i.hearing_id = h.id order by i.ordinal)"
        " from core.hearings h where h.source_key = %s",
        (ref.source_key,),
    )
    row = cur.fetchone()
    db.commit()
    return tuple(row) if row is not None else ()


def ref_of(name: str) -> hearings.HearingRef:
    page = keep_agendas(fixture("committee-2026-HJUD"), [name])
    committee, chamber = hearings.committee_name(page)
    agenda = [a for a in hearings.parse_agendas(page, "HJUD", committee, chamber) if name in a.url][
        0
    ]
    return hearings.parse_agenda(fixture(f"agenda-{name[:-4]}"), agenda)


# --- parse -------------------------------------------------------------------------------------


def test_the_index_lists_the_standing_committees() -> None:
    found = hearings.parse_committees(fixture("index-2026"), 2026)
    assert len(found) == 24
    assert {"code": "HJUD", "url": COMMITTEE_URL} in found


def test_a_committee_page_lists_its_agendas() -> None:
    name, chamber = hearings.committee_name(fixture("committee-2026-HJUD"))
    assert name == NAME
    assert chamber == "id-lower"
    found = hearings.parse_agendas(fixture("committee-2026-HJUD"), "HJUD", name, chamber)
    assert len(found) == 27
    assert any(a.url.endswith(PAST) and a.day.isoformat() == "2026-01-15" for a in found)


def test_an_agenda_names_its_meeting_and_bills() -> None:
    ref = ref_of(FUTURE)
    assert ref.day.isoformat() == "2026-02-03"
    assert ref.starts_at == datetime(2026, 2, 3, 13, 30, tzinfo=hearings.ZONE)
    assert ref.chamber_id == "id-lower"
    assert ref.committee_name == NAME
    assert ref.location == "EW42"
    assert ref.status == "changed"  # the PDF is an amended agenda
    assert [b.identifier for b in ref.items] == ["H 525"]
    cancelled = ref_of(CANCELLED)
    assert cancelled.status == "cancelled"


# --- database ----------------------------------------------------------------------------------


def test_a_live_run_writes_the_meetings_and_the_second_writes_nothing(
    db: Any, raw: LocalRawStore
) -> None:
    seed(db)
    page = keep_agendas(fixture("committee-2026-HJUD"), [PAST, FUTURE, CANCELLED])
    first = run(db, raw, IdReplay(page))
    assert first.status == "succeeded", first.errors
    assert (
        count(db, "select count(*) from core.hearings where source_key like %s", f"{PREFIX}%") == 3
    )
    future = ref_of(FUTURE)
    found = hearing(db, future)
    assert found[0] == "changed"
    assert found[1] == datetime(2026, 2, 3, 13, 30, tzinfo=hearings.ZONE)
    assert found[2] == ["H 525"]
    assert hearing(db, ref_of(CANCELLED))[0] == "cancelled"
    stored = count(db, "select count(*) from ingest.raw_objects")
    events = count(db, "select count(*) from core.bill_events")
    assert events > 0

    second = run(db, raw, IdReplay(page), NOW + timedelta(minutes=5))
    assert second.status == "succeeded", second.errors
    assert count(db, "select count(*) from core.hearings") == 3
    assert count(db, "select count(*) from ingest.raw_objects") == stored
    assert count(db, "select count(*) from core.bill_events") == events


def test_a_dropped_future_meeting_is_cancelled(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    run(db, raw, IdReplay(keep_agendas(fixture("committee-2026-HJUD"), [PAST, FUTURE])))
    future = ref_of(FUTURE)
    assert hearing(db, future)[0] == "changed"
    only_past = IdReplay(keep_agendas(fixture("committee-2026-HJUD"), [PAST]))
    result = run(db, raw, only_past, NOW + timedelta(hours=1))
    assert result.status == "succeeded", result.errors
    assert hearing(db, future)[0] == "cancelled"


def test_a_past_meeting_is_left_alone(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    later = datetime(2026, 2, 10, 12, tzinfo=UTC)
    run(db, raw, IdReplay(keep_agendas(fixture("committee-2026-HJUD"), [PAST, FUTURE])), later)
    future = ref_of(FUTURE)
    assert hearing(db, future)[0] == "changed"
    only_past = IdReplay(keep_agendas(fixture("committee-2026-HJUD"), [PAST]))
    result = run(db, raw, only_past, later + timedelta(hours=1))
    assert result.status == "succeeded", result.errors
    assert hearing(db, future)[0] == "changed"


def test_the_backfill_writes_no_events_links_the_bills_and_resumes(
    db: Any, raw: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(hearings, "BATCH", 1)
    seed(db)
    past, future = ref_of(PAST), ref_of(FUTURE)
    save_cursor(
        db,
        HEARINGS_SOURCE,
        ID,
        Cursor(
            {
                "raw": {},
                "list": [
                    {
                        "url": past.agenda_url,
                        "code": past.code,
                        "name": past.committee_name,
                        "chamber": "id-lower",
                        "day": past.day.isoformat(),
                        "time": past.starts_at.strftime("%H:%M"),
                        "status": past.status,
                    },
                    {
                        "url": future.agenda_url,
                        "code": future.code,
                        "name": future.committee_name,
                        "chamber": "id-lower",
                        "day": future.day.isoformat(),
                        "time": future.starts_at.strftime("%H:%M"),
                        "status": future.status,
                    },
                ],
                "index": 0,
            }
        ),
    )
    http = IdReplay(keep_agendas(fixture("committee-2026-HJUD"), [PAST, FUTURE]))
    later = datetime(2026, 5, 1, 12, tzinfo=UTC)
    first = run(db, raw, http, later, kind="backfill")
    assert first is not None and first.status == "succeeded", first and first.errors
    assert count(db, "select count(*) from core.bill_events") == 0
    assert count(db, "select count(*) from core.hearings") == 1
    assert load_cursor(db, HEARINGS_SOURCE, ID).value["index"] == 1
    second = run(db, raw, http, later, kind="backfill")
    assert second is not None and second.status == "succeeded", second and second.errors
    assert count(db, "select count(*) from core.hearings") == 2
    found = hearing(db, future)
    assert found[2] == ["H 525"]
    stored = count(db, "select count(*) from ingest.raw_objects")

    state = load_cursor(db, HEARINGS_SOURCE, ID).value
    state["index"] = 0
    save_cursor(db, HEARINGS_SOURCE, ID, Cursor(state))
    for _ in range(2):
        again = run(db, raw, http, later, kind="backfill")
        assert again is not None and again.status == "succeeded", again and again.errors
    assert count(db, "select count(*) from ingest.raw_objects") == stored
    assert count(db, "select count(*) from core.bill_events") == 0
    assert count(db, "select count(*) from core.hearings") == 2


def test_a_room_number_run_into_the_time_reads_the_time() -> None:
    # Agenda text is matched with its spaces removed, so "Room EW42 1:30 P.M." reads
    # "RoomEW421:30P.M."; the backfill used to stop on hour 33 (K-565).
    assert hearings.clock_time("RoomEW421:30P.M.") == time(13, 30)
    assert hearings.clock_time("8:00A.M.RoomWW53") == time(8, 0)
    assert hearings.clock_time("12:00P.M.") == time(12, 0)
    assert hearings.clock_time("noclock") is None


def test_untitled_committee_is_empty_only_without_meetings() -> None:
    from unittest.mock import Mock

    page = fixture("committee-2026-HJUD")
    for body, empty in [(b"<html></html>", True), (page.replace(b"<title>", b""), False)]:
        ctx = Mock(client=IdReplay(body), counts=Counter(), errors=[])
        assert hearings._discover_year(ctx, hearings._state({}), 2026) == []
        assert ctx.counts["empty_committee_pages"] == int(empty)
        assert ctx.errors == (
            [] if empty else [{"ref": COMMITTEE_URL, "error": "a committee page has no title"}]
        )
