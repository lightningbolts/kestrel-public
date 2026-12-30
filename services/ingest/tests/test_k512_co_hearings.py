"""K-512: Colorado committee meetings (decision 0562).

The Schedule page, the committee list, the House Judiciary committee page, its May 5, 2026 staff
summary and the December 7, 2026 Joint Budget Committee agenda were recorded once on 2026-12-05
from `leg.colorado.gov`. No test calls the live site (rule 14).
"""

from __future__ import annotations

import gzip
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fast.kit import Recorded, ReplayHttp, count
from kestrel_ingest.adapters.co_leg import hearings
from kestrel_ingest.adapters.co_leg.hearings import HEARINGS_SOURCE, PREFIX
from kestrel_ingest.adapters.co_leg.parse import CO
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor
from wa_wslws.conftest import conn as _conn  # noqa: F401  (pytest fixtures)
from wa_wslws.conftest import scratch_db  # noqa: F401  (pytest fixtures)
from wa_wslws.conftest import store as _store  # noqa: F401  (pytest fixtures)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "co_leg_hearings"
NOW = datetime(2026, 12, 5, 15, 0, tzinfo=UTC)  # 8 AM in Denver
JBC = "Joint Budget Committee"
AUDIT = "Legislative Audit Committee"
AGENDA = "https://leg.colorado.gov/agenda/committee/2026111615160812"
SUMMARY = "7785"


@pytest.fixture
def db(request: pytest.FixtureRequest) -> Any:
    return request.getfixturevalue("_conn")


@pytest.fixture
def raw(request: pytest.FixtureRequest) -> LocalRawStore:
    return request.getfixturevalue("_store")  # type: ignore[no-any-return]


def fixture(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.gz").read_bytes())


def rows(body: bytes, keep: str, agenda: bool = True) -> bytes:
    """The real schedule with every meeting row but one taken out (K-510 trims a list this
    way); the day headings and table structure stay. `agenda=False` also drops the row's agenda
    link, for a test that does not record that agenda page."""
    text = body.decode("utf-8", "replace")

    kept = False

    def choose(m: re.Match[str]) -> str:
        nonlocal kept
        block = m.group(0)
        if "<th" in block:
            return block
        if keep not in block or kept:
            return ""
        kept = True
        if not agenda:
            block = re.sub(r'<a[^>]*href="/agenda/committee/[^"]*"[^>]*>.*?</a>', "", block)
        return block

    text = re.sub(r"<tr[^>]*>.*?</tr>", choose, text, flags=re.S)
    return text.encode()


def routes(schedule: bytes, agenda: bool = True) -> ReplayHttp:
    out = {hearings.SCHEDULE: Recorded(schedule, "text/html")}
    if agenda:
        out[AGENDA] = Recorded(fixture("agenda-jbc-2026-12-07.html"), "text/html")
    return ReplayHttp(out)


def seed(db: Any) -> None:
    ensure_state(db, "co")
    cur = db.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2026A', '2026 Regular Session', 'regular',"
        " true, '2026-01-14', '2026-05-13')",
        (CO,),
    )
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = '2026A'", (CO,)
    )
    session = cur.fetchone()[0]
    for kind, number in (("HB", 1426), ("SB", 169), ("SB", 174), ("SB", 177), ("HB", 1427)):
        chamber = "co-lower" if kind == "HB" else "co-upper"
        cur.execute(
            "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
            " base_number, identifier, title, stage, content_hash, changed_at)"
            " values (%s, %s, %s, %s, %s, %s, %s, 'in_committee', '\\x00', now())",
            (CO, session, chamber, kind, number, f"{kind} {number}", f"Title of {kind} {number}"),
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


def key_of(body: bytes, committee: str) -> str:
    return [r for r in hearings.parse_schedule(body) if r.committee == committee][0].source_key


# --- parse -------------------------------------------------------------------------------------


def test_the_schedule_names_the_upcoming_meetings() -> None:
    found = hearings.parse_schedule(fixture("schedule.html"))
    assert len(found) == 19
    jbc = [r for r in found if r.committee == JBC and r.day == date(2026, 12, 7)][0]
    assert jbc.starts_at == datetime(2026, 12, 7, 9, 0, tzinfo=hearings.ZONE)
    assert jbc.location == "JBC"
    assert jbc.agenda_url == AGENDA
    assert jbc.chamber_id is None


def test_a_committee_page_lists_its_meeting_ids() -> None:
    found = hearings.parse_activity(
        fixture("committee-house-judiciary.html"), "Judiciary", "co-lower"
    )
    assert found[0] == {"id": "7825", "day": "2026-05-11"}


def test_a_summary_names_the_committee_time_and_bills() -> None:
    ref = hearings.parse_summary(fixture("summary-7785.html"), SUMMARY)
    assert ref.committee == "JUDICIARY"
    assert ref.chamber_id == "co-lower"
    assert ref.day == date(2026, 5, 5)
    assert ref.starts_at == datetime(2026, 5, 5, 14, 31, 58, tzinfo=hearings.ZONE)
    assert ref.location == "HCR 0107"
    assert [b.identifier for b in ref.items] == ["HB 1426", "SB 169", "SB 174", "SB 177", "HB 1427"]


# --- database ----------------------------------------------------------------------------------


def test_a_live_run_writes_the_meeting_and_the_second_writes_nothing(
    db: Any, raw: LocalRawStore
) -> None:
    seed(db)
    first = run(db, raw, routes(rows(fixture("schedule.html"), JBC)))
    assert first.status == "succeeded", first.errors
    assert (
        count(db, "select count(*) from core.hearings where source_key like %s", f"{PREFIX}%") == 1
    )
    key = key_of(rows(fixture("schedule.html"), JBC), JBC)
    found = hearing(db, key)
    assert found[0] == "scheduled"
    assert found[1] == datetime(2026, 12, 7, 9, 0, tzinfo=hearings.ZONE)
    stored = count(db, "select count(*) from ingest.raw_objects")

    second = run(db, raw, routes(rows(fixture("schedule.html"), JBC)), NOW + timedelta(minutes=5))
    assert second.status == "succeeded", second.errors
    assert count(db, "select count(*) from core.hearings") == 1
    assert count(db, "select count(*) from ingest.raw_objects") == stored
    assert count(db, "select count(*) from core.bill_events") == 0


def test_a_dropped_future_meeting_is_cancelled(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    first = run(db, raw, routes(rows(fixture("schedule.html"), JBC)))
    assert first.status == "succeeded", first.errors
    key = key_of(rows(fixture("schedule.html"), JBC), JBC)
    assert hearing(db, key)[0] == "scheduled"
    result = run(
        db,
        raw,
        routes(rows(fixture("schedule.html"), AUDIT, agenda=False)),
        NOW + timedelta(hours=1),
    )
    assert result.status == "succeeded", result.errors
    assert hearing(db, key)[0] == "cancelled"


def test_a_past_meeting_is_left_alone(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    later = datetime(2026, 12, 20, 15, tzinfo=UTC)
    run(db, raw, routes(rows(fixture("schedule.html"), JBC)), later)
    key = key_of(rows(fixture("schedule.html"), JBC), JBC)
    assert hearing(db, key)[0] == "scheduled"
    result = run(
        db,
        raw,
        routes(rows(fixture("schedule.html"), AUDIT, agenda=False)),
        later + timedelta(hours=1),
    )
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
        CO,
        Cursor(
            {
                "committees": [
                    {
                        "name": "JUDICIARY",
                        "chamber": "co-lower",
                        "url": "https://leg.colorado.gov/committees/2026A/house/Judiciary",
                        "meetings": [{"id": SUMMARY, "day": "2026-05-05"}],
                    }
                ],
                "index": 0,
                "meeting": 0,
            }
        ),
    )
    http = ReplayHttp(
        {
            f"https://leg.colorado.gov/committee_meeting_summary/{SUMMARY}": Recorded(
                fixture("summary-7785.html"), "text/html"
            )
        }
    )
    first = run(db, raw, http, NOW, kind="backfill")
    assert first is not None and first.status == "succeeded", first and first.errors
    assert count(db, "select count(*) from core.bill_events") == 0
    assert count(db, "select count(*) from core.hearings") == 1
    cur = db.cursor()
    cur.execute("select source_key, status from core.hearings")
    key, status = cur.fetchone()
    db.commit()
    assert status == "held"
    assert hearing(db, str(key))[3] == ["HB 1426", "SB 169", "SB 174", "SB 177", "HB 1427"]
    assert load_cursor(db, HEARINGS_SOURCE, CO).value["index"] == 1
    stored = count(db, "select count(*) from ingest.raw_objects")

    state = load_cursor(db, HEARINGS_SOURCE, CO).value
    state["index"], state["meeting"] = 0, 0
    save_cursor(db, HEARINGS_SOURCE, CO, Cursor(state))
    again = run(db, raw, http, NOW, kind="backfill")
    assert again is not None and again.status == "succeeded", again and again.errors
    assert count(db, "select count(*) from ingest.raw_objects") == stored
    assert count(db, "select count(*) from core.bill_events") == 0
