"""K-514: Hawaii committee hearings (decision 0564).

The upcoming-hearings page, the 2025 and 2026 notice-directory listings, and five notices were
recorded once on 2026-12-05 from `data.capitol.hawaii.gov`. No test calls the site (rule 14).
"""

from __future__ import annotations

import gzip
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fast.kit import count
from kestrel_ingest.adapters.hi_capitol import hearings
from kestrel_ingest.adapters.hi_capitol.hearings import HEARINGS_SOURCE
from kestrel_ingest.adapters.hi_capitol.parse import HI
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.http import Response
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor
from wa_wslws.conftest import conn as _conn  # noqa: F401  (pytest fixtures)
from wa_wslws.conftest import scratch_db  # noqa: F401  (pytest fixtures)
from wa_wslws.conftest import store as _store  # noqa: F401  (pytest fixtures)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "hi_capitol_hearings"
NOW = datetime(2025, 1, 28, 12, 0, tzinfo=UTC)  # 2 AM in Honolulu
JHA = (
    "https://data.capitol.hawaii.gov/sessions/session2025/hearingnotices/HEARING_JHA_01-28-25_.HTM"
)
DEFER = "https://data.capitol.hawaii.gov/sessions/session2025/hearingnotices/HEARING_HRE_02-04-25_DEFER_.HTM"


@pytest.fixture
def db(request: pytest.FixtureRequest) -> Any:
    return request.getfixturevalue("_conn")


@pytest.fixture
def raw(request: pytest.FixtureRequest) -> LocalRawStore:
    return request.getfixturevalue("_store")  # type: ignore[no-any-return]


def fixture(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.gz").read_bytes())


def upcoming_page(rows: list[tuple[str, str, str, str, str]]) -> bytes:
    """A minimal upcoming page: (date text, committee code, room, chamber, notice URL)."""
    body = []
    for i, (when, code, room, chamber, url) in enumerate(rows):
        body.append(
            f'<span id="MainContent_GridView2_LabelDate_{i}">{when}</span>'
            f'<span id="MainContent_GridView2_LabelCommittee_{i}">{code}</span>'
            f'<span id="MainContent_GridView2_LabelRoom_{i}">{room}</span>'
            f'<span id="MainContent_GridView2_LabelEnteredBy_{i}">{chamber}</span>'
            f'<a id="MainContent_GridView2_HyperLink2_{i}" href="{url}">notice</a>'
        )
    return "".join(body).encode()


class HiReplay:
    def __init__(self, upcoming: bytes, notices: dict[str, bytes]) -> None:
        self.upcoming = upcoming
        self.notices = notices

    def get(self, url: str, **_: Any) -> Response:
        if url == hearings.UPCOMING:
            return Response(url, 200, "text/html", self.upcoming)
        if url in self.notices:
            return Response(url, 200, "text/html", self.notices[url])
        raise AssertionError(f"no recorded answer for {url}")


def seed(db: Any) -> None:
    ensure_state(db, "hi")
    cur = db.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2025-2026', '33rd Legislature', 'biennium',"
        " true, '2025-01-15', '2026-05-01')",
        (HI,),
    )
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = '2025-2026'",
        (HI,),
    )
    session = cur.fetchone()[0]
    for kind, number in (("HB", 131), ("HB", 411), ("SB", 1232)):
        chamber = "hi-lower" if kind == "HB" else "hi-upper"
        cur.execute(
            "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
            " base_number, identifier, title, stage, content_hash, changed_at)"
            " values (%s, %s, %s, %s, %s, %s, %s, 'in_committee', '\\x00', now())",
            (HI, session, chamber, kind, number, f"{kind} {number}", f"Title of {kind} {number}"),
        )
    db.commit()


def run(
    db: Any,
    raw: LocalRawStore,
    http: HiReplay,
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


def key_of(ref: hearings.HearingRef) -> str:
    return ref.source_key


# --- parse -------------------------------------------------------------------------------------


def test_the_upcoming_page_names_its_hearings() -> None:
    found = hearings.parse_upcoming(fixture("upcoming"))
    assert len(found) == 2
    stf = [r for r in found if r.code == "STF"][0]
    assert stf.day == date(2026, 12, 9)
    assert stf.starts_at == datetime(2026, 12, 9, 9, 0, tzinfo=hearings.ZONE)
    assert stf.chamber_id == "hi-lower"
    assert stf.agenda_url is not None and stf.agenda_url.endswith("HEARING_STF_12-09-26_INFO_.HTM")


def test_a_notice_names_the_committee_time_place_and_bills() -> None:
    ref = hearings.parse_notice(
        fixture("notice-HEARING_JHA_01-28-25_"), "HEARING_JHA_01-28-25_.HTM"
    )
    assert ref.code == "JHA"
    assert ref.day == date(2025, 1, 28)
    assert ref.starts_at == datetime(2025, 1, 28, 14, 0, tzinfo=hearings.ZONE)
    assert ref.chamber_id == "hi-lower"
    assert ref.committee_name == "JUDICIARY & HAWAIIAN AFFAIRS"
    assert ref.location == "Conference Room 325"
    assert ref.status == "scheduled"
    assert [b.identifier for b in ref.items][:3] == ["HB 131", "HB 411", "HB 412"]


def test_a_deferred_notice_is_cancelled() -> None:
    ref = hearings.parse_notice(
        fixture("notice-HEARING_HRE_02-04-25_DEFER_"), "HEARING_HRE_02-04-25_DEFER_.HTM"
    )
    assert ref.status == "cancelled"
    assert ref.chamber_id == "hi-upper"
    assert "SB 1232" in [b.identifier for b in ref.items]


def test_the_archive_lists_its_notices() -> None:
    found = hearings.parse_directory(fixture("directory-2025"))
    names = [name for name, _ in found]
    assert len(found) > 800
    assert "HEARING_JHA_01-28-25_.HTM" in names
    assert all(name.lower().endswith(".htm") for name in names)


# --- database ----------------------------------------------------------------------------------


def test_a_live_run_writes_the_meeting_and_the_second_writes_nothing(
    db: Any, raw: LocalRawStore
) -> None:
    seed(db)
    http = HiReplay(
        upcoming_page([("Tue Jan 28, 2025 2:00PM", "JHA", "325", "H", JHA)]),
        {JHA: fixture("notice-HEARING_JHA_01-28-25_")},
    )
    first = run(db, raw, http)
    assert first.status == "succeeded", first.errors
    ref = hearings.parse_notice(
        fixture("notice-HEARING_JHA_01-28-25_"), "HEARING_JHA_01-28-25_.HTM"
    )
    found = hearing(db, key_of(ref))
    assert found[0] == "scheduled"
    assert found[1] == datetime(2025, 1, 28, 14, 0, tzinfo=hearings.ZONE)
    assert found[2] == ["HB 131", "HB 411"]
    stored = count(db, "select count(*) from ingest.raw_objects")
    events = count(db, "select count(*) from core.bill_events")
    assert events > 0

    second = run(db, raw, http, NOW + timedelta(minutes=5))
    assert second.status == "succeeded", second.errors
    assert count(db, "select count(*) from core.hearings") == 1
    assert count(db, "select count(*) from ingest.raw_objects") == stored
    assert count(db, "select count(*) from core.bill_events") == events


def test_a_dropped_future_hearing_is_cancelled(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    notice = fixture("notice-HEARING_JHA_01-28-25_")
    http = HiReplay(
        upcoming_page([("Tue Jan 28, 2025 2:00PM", "JHA", "325", "H", JHA)]),
        {JHA: notice},
    )
    run(db, raw, http)
    ref = hearings.parse_notice(notice, "HEARING_JHA_01-28-25_.HTM")
    assert hearing(db, key_of(ref))[0] == "scheduled"
    empty = HiReplay(upcoming_page([]), {})
    result = run(db, raw, empty, NOW + timedelta(hours=1))
    assert result.status == "succeeded", result.errors
    assert hearing(db, key_of(ref))[0] == "cancelled"


def test_a_past_hearing_is_left_alone(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    notice = fixture("notice-HEARING_JHA_01-28-25_")
    later = datetime(2025, 2, 5, 12, tzinfo=UTC)
    http = HiReplay(
        upcoming_page([("Tue Jan 28, 2025 2:00PM", "JHA", "325", "H", JHA)]),
        {JHA: notice},
    )
    run(db, raw, http, later)
    ref = hearings.parse_notice(notice, "HEARING_JHA_01-28-25_.HTM")
    assert hearing(db, key_of(ref))[0] == "held"
    result = run(db, raw, HiReplay(upcoming_page([]), {}), later + timedelta(hours=1))
    assert result.status == "succeeded", result.errors
    assert hearing(db, key_of(ref))[0] == "held"


def test_the_backfill_writes_no_events_links_the_bills_and_resumes(
    db: Any, raw: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(hearings, "BATCH", 1)
    seed(db)
    jha = "HEARING_JHA_01-28-25_.HTM"
    defer = "HEARING_HRE_02-04-25_DEFER_.HTM"
    save_cursor(
        db,
        HEARINGS_SOURCE,
        HI,
        Cursor(
            {
                "raw": {},
                "list": [[jha, JHA], [defer, DEFER]],
                "index": 0,
            }
        ),
    )
    http = HiReplay(
        upcoming_page([]),
        {
            JHA: fixture("notice-HEARING_JHA_01-28-25_"),
            DEFER: fixture("notice-HEARING_HRE_02-04-25_DEFER_"),
        },
    )
    backfill_now = datetime(2025, 2, 10, 12, tzinfo=UTC)
    first = run(db, raw, http, backfill_now, kind="backfill")
    assert first is not None and first.status == "succeeded", first and first.errors
    assert count(db, "select count(*) from core.bill_events") == 0
    jha_ref = hearings.parse_notice(fixture("notice-HEARING_JHA_01-28-25_"), jha)
    found = hearing(db, key_of(jha_ref))
    assert found[0] == "held"
    assert "HB 131" in found[2]
    assert load_cursor(db, HEARINGS_SOURCE, HI).value["index"] == 1

    second = run(db, raw, http, backfill_now, kind="backfill")
    assert second is not None and second.status == "succeeded", second and second.errors
    assert count(db, "select count(*) from core.bill_events") == 0
    assert count(db, "select count(*) from core.hearings") == 2
    defer_ref = hearings.parse_notice(fixture("notice-HEARING_HRE_02-04-25_DEFER_"), defer)
    assert hearing(db, key_of(defer_ref))[0] == "cancelled"
    assert load_cursor(db, HEARINGS_SOURCE, HI).value["index"] == 2
    stored = count(db, "select count(*) from ingest.raw_objects")

    state = load_cursor(db, HEARINGS_SOURCE, HI).value
    state["index"] = 0
    save_cursor(db, HEARINGS_SOURCE, HI, Cursor(state))
    for _ in range(2):
        again = run(db, raw, http, backfill_now, kind="backfill")
        assert again is not None and again.status == "succeeded", again and again.errors
    assert count(db, "select count(*) from ingest.raw_objects") == stored
    assert count(db, "select count(*) from core.bill_events") == 0
    assert count(db, "select count(*) from core.hearings") == 2


def test_a_summary_link_keeps_its_row_and_reads_no_notice(db: Any, raw: LocalRawStore) -> None:
    # K-899: FIN's informational row links a summary file, not a notice. The row stays (so the
    # stored meeting is not cancelled) and nothing is fetched for it, so the run has no error.
    seed(db)
    summary = "HEARING_FIN_2027_SUMMARY_INFO_.HTM"
    rows = [
        ("Tue Jan 28, 2025 2:00PM", "JHA", "325", "H", JHA),
        ("Tue Jan 28, 2025 9:30AM", "FIN", "308", "H", summary),
    ]
    http = HiReplay(upcoming_page(rows), {JHA: fixture("notice-HEARING_JHA_01-28-25_")})
    first = run(db, raw, http)
    assert first.status == "succeeded", first.errors
    meetings = count(db, "select count(*) from core.hearings where status = 'scheduled'")
    assert meetings == 2
    second = run(db, raw, http, NOW + timedelta(minutes=5))
    assert second.status == "succeeded", second.errors
    assert count(db, "select count(*) from core.hearings where status = 'scheduled'") == 2
