"""K-512: Wisconsin committee meetings (decision 0562).

The schedule print views were recorded once from
`committeeschedule.legis.wisconsin.gov` on 2026-12-05: the week of 2026-01-05 (the 2026 session,
with a changed and a cancelled meeting), the week of 2026-12-07 (one interim meeting), and the
week of 2026-12-21 (no meetings). No test calls the live source (rule 14).
"""

from __future__ import annotations

import gzip
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fast.kit import Recorded, ReplayHttp, count
from kestrel_ingest.adapters.wi_legis import hearings, parse
from kestrel_ingest.adapters.wi_legis.hearings import HEARINGS_SOURCE, PREFIX
from kestrel_ingest.adapters.wi_legis.parse import WI
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import save_cursor
from wa_wslws.conftest import conn as _conn  # noqa: F401  (pytest fixtures)
from wa_wslws.conftest import scratch_db  # noqa: F401  (pytest fixtures)
from wa_wslws.conftest import store as _store  # noqa: F401  (pytest fixtures)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "wi_legis_hearings"
NOW = datetime(2026, 1, 6, 15, 0, tzinfo=UTC)  # 9 AM in Madison
PAST = date(2026, 1, 5)
CHANGED_WEEK = date(2026, 1, 5)
UPCOMING_WEEK = date(2026, 12, 7)
EMPTY_WEEK = date(2026, 12, 21)


@pytest.fixture
def db(request: pytest.FixtureRequest) -> Any:
    return request.getfixturevalue("_conn")


@pytest.fixture
def raw(request: pytest.FixtureRequest) -> LocalRawStore:
    return request.getfixturevalue("_store")  # type: ignore[no-any-return]


def fixture(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"week-{name}.html.gz").read_bytes())


def routes(weeks: dict[date, str]) -> ReplayHttp:
    return ReplayHttp(
        {
            parse.schedule_url(week): Recorded(fixture(name), "text/html")
            for week, name in weeks.items()
        }
    )


def seed(db: Any) -> None:
    ensure_state(db, "wi")
    cur = db.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2025', '2025 Regular Session', 'biennium', true,"
        " '2025-01-06', '2026-12-31')",
        (WI,),
    )
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = '2025'", (WI,)
    )
    session = cur.fetchone()[0]
    cur.execute(
        "insert into core.committees (jurisdiction_id, chamber_id, name, classification,"
        " source_key) values (%s, 'wi-upper', 'Education', 'committee', 'test/wi/education')",
        (WI,),
    )
    for kind, number in (("SB", 588), ("AB", 492), ("SB", 580), ("AB", 668)):
        chamber = "wi-upper" if kind == "SB" else "wi-lower"
        cur.execute(
            "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
            " base_number, identifier, title, stage, content_hash, changed_at)"
            " values (%s, %s, %s, %s, %s, %s, %s, 'in_committee', '\\x00', now())",
            (WI, session, chamber, kind, number, f"{kind} {number}", f"Title of {kind} {number}"),
        )
    db.commit()


def run(
    db: Any,
    raw: LocalRawStore,
    http: ReplayHttp,
    now: datetime = NOW,
    kind: str = "live",
    weeks: int = 1,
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


# --- parse -------------------------------------------------------------------------------------


def test_a_week_parses_into_meetings_with_status_and_bills() -> None:
    found = hearings.meetings(fixture("2026-01-05"), CHANGED_WEEK)
    assert len(found) == 47
    education = [m for m in found if m.committee_name == "Education"][0]
    assert education.chamber_id == "wi-upper"
    assert education.starts_at == datetime(2026, 1, 6, 10, 0, tzinfo=hearings.ZONE)
    assert education.location == "300 Southeast"
    assert [i.bill.identifier for i in education.items if i.bill][:2] == ["SB 588", "AB 592"]
    assert {m.status for m in found} == {"scheduled", "changed", "cancelled"}


def test_a_joint_council_meeting_has_no_chamber() -> None:
    found = hearings.meetings(fixture("2026-12-07"), UPCOMING_WEEK)
    assert len(found) == 1
    assert found[0].chamber_id is None
    assert found[0].committee_name == "Legislative Council - 2026 Floodplain Restoration"
    assert found[0].kind == "joint_committee"


# --- database ----------------------------------------------------------------------------------


def test_a_live_run_writes_the_meetings_and_the_second_writes_nothing(
    db: Any, raw: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(hearings, "LIVE_WEEKS", 1)
    seed(db)
    first = run(db, raw, routes({PAST: "2026-01-05"}))
    assert first.status == "succeeded", first.errors
    assert (
        count(db, "select count(*) from core.hearings where source_key like %s", f"{PREFIX}%") == 47
    )
    education = hearing(db, "wi-legis:hearing:2026-01-05:35a77b519cc0b0d4")
    assert education[0] == "scheduled"
    assert education[2] == "Education"
    assert education[3] == ["SB 588"]
    stored = count(db, "select count(*) from ingest.raw_objects")

    second = run(db, raw, routes({PAST: "2026-01-05"}), NOW + timedelta(minutes=5))
    assert second.status == "succeeded", second.errors
    assert count(db, "select count(*) from core.hearings") == 47
    assert count(db, "select count(*) from ingest.raw_objects") == stored
    assert count(db, "select count(*) from core.bill_events") == 0


def test_a_dropped_future_meeting_is_cancelled(
    db: Any, raw: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(hearings, "LIVE_WEEKS", 1)
    seed(db)
    first_now = datetime(2026, 12, 8, 15, tzinfo=UTC)
    run(db, raw, routes({UPCOMING_WEEK: "2026-12-07"}), first_now)
    key = f"{PREFIX}{UPCOMING_WEEK.isoformat()}:7e4ced222342081d"
    assert hearing(db, key)[0] == "scheduled"
    second_now = first_now + timedelta(hours=1)
    result = run(db, raw, routes({UPCOMING_WEEK: "2026-12-21"}), second_now)
    assert result.status == "succeeded", result.errors
    assert hearing(db, key)[0] == "cancelled"


def test_a_past_meeting_is_left_alone(
    db: Any, raw: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(hearings, "LIVE_WEEKS", 1)
    seed(db)
    run(db, raw, routes({PAST: "2026-01-05"}), NOW)
    key = "wi-legis:hearing:2026-01-05:35a77b519cc0b0d4"
    assert hearing(db, key)[0] == "scheduled"
    later = NOW + timedelta(days=7)
    result = run(db, raw, routes({date(2026, 1, 12): "2026-12-21"}), later)
    assert result.status == "succeeded", result.errors
    assert hearing(db, key)[0] == "scheduled"


def test_the_backfill_writes_no_events_and_resumes(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    save_cursor(db, HEARINGS_SOURCE, WI, Cursor({"next_week": PAST.isoformat()}))
    first = run(db, raw, routes({PAST: "2026-01-05"}), NOW, kind="backfill")
    assert first is not None and first.status == "succeeded", first and first.errors
    assert count(db, "select count(*) from core.bill_events") == 0
    assert count(db, "select count(*) from core.hearings") == 47
    stored = count(db, "select count(*) from ingest.raw_objects")

    again = run(db, raw, ReplayHttp({}), NOW, kind="backfill")
    assert again is not None and again.status == "succeeded", again and again.errors
    assert count(db, "select count(*) from ingest.raw_objects") == stored
    assert count(db, "select count(*) from core.bill_events") == 0
