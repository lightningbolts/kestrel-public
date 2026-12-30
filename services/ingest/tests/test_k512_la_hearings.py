"""K-512: Louisiana committee hearings (decision 0562).

The Scheduled Meetings page and three agenda pages were recorded once on 2026-12-05 from
`legis.la.gov`: House and Governmental Affairs (26189), Education (26182, revised), and the Joint
Legislative Committee on the Budget (26186, revised). No test calls the live site (rule 14).
Louisiana keeps no past meeting list; the backfill is a one-pass silent read.
"""

from __future__ import annotations

import gzip
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fast.kit import Recorded, ReplayHttp, count
from kestrel_ingest.adapters.la_legis import hearings
from kestrel_ingest.adapters.la_legis.hearings import PREFIX
from kestrel_ingest.adapters.la_legis.parse import LA
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from wa_wslws.conftest import conn as _conn  # noqa: F401  (pytest fixtures)
from wa_wslws.conftest import scratch_db  # noqa: F401  (pytest fixtures)
from wa_wslws.conftest import store as _store  # noqa: F401  (pytest fixtures)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "la_legis_hearings"
NOW = datetime(2026, 12, 5, 15, 0, tzinfo=UTC)  # 9 AM in Baton Rouge
FIRST = "26189"
OTHER = "26182"


@pytest.fixture
def db(request: pytest.FixtureRequest) -> Any:
    return request.getfixturevalue("_conn")


@pytest.fixture
def raw(request: pytest.FixtureRequest) -> LocalRawStore:
    return request.getfixturevalue("_store")  # type: ignore[no-any-return]


def fixture(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.html.gz").read_bytes())


def only(body: bytes, meeting: str) -> bytes:
    """The real schedule with every meeting row but one taken out."""
    text = body.decode("utf-8", "replace")
    text = re.sub(
        r'<tr valign="top">.*?</tr>',
        lambda m: m.group(0) if meeting in m.group(0) else "",
        text,
        flags=re.S,
    )
    return text.encode()


def routes(meeting: str) -> ReplayHttp:
    return ReplayHttp(
        {
            hearings.BYCMTE: Recorded(only(fixture("bycmte"), meeting), "text/html"),
            f"https://legis.la.gov/legis/Agenda.aspx?m={meeting}": Recorded(
                fixture(f"agenda-{meeting}"), "text/html"
            ),
        }
    )


def seed(db: Any) -> None:
    ensure_state(db, "la")
    cur = db.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2026', '2026 Regular Session', 'regular', true,"
        " '2026-03-09', '2026-06-01') on conflict do nothing",
        (LA,),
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
        "select h.status, h.starts_at, h.location from core.hearings h where h.source_key = %s",
        (key,),
    )
    row = cur.fetchone()
    db.commit()
    return tuple(row) if row is not None else ()


# --- parse -------------------------------------------------------------------------------------


def test_the_schedule_names_house_senate_and_joint_meetings() -> None:
    found = hearings.parse_bycmte(fixture("bycmte"), NOW.date())
    assert len(found) == 14
    house = [r for r in found if r.meeting_id == FIRST][0]
    assert house.committee == "House and Governmental Affairs"
    assert house.chamber_id == "la-lower"
    assert house.starts_at == datetime(2026, 12, 10, 11, 0, tzinfo=hearings.ZONE)
    assert house.location == "Room 2"
    assert [r for r in found if r.meeting_id == "26184"][0].chamber_id == "la-upper"
    assert [r for r in found if r.meeting_id == "26186"][0].chamber_id is None


def test_an_agenda_page_keeps_the_committee_and_marks_a_revision() -> None:
    found = hearings.parse_bycmte(fixture("bycmte"), NOW.date())
    ref = [r for r in found if r.meeting_id == OTHER][0]
    out = hearings.parse_agenda(fixture(f"agenda-{OTHER}"), ref)
    assert out.committee == "Education"
    assert out.starts_at == datetime(2026, 12, 10, 15, 0, tzinfo=hearings.ZONE)
    assert out.location == "Room 1"
    assert out.status == "changed"


# --- database ----------------------------------------------------------------------------------


def test_a_live_run_writes_the_meeting_and_the_second_writes_nothing(
    db: Any, raw: LocalRawStore
) -> None:
    seed(db)
    first = run(db, raw, routes(FIRST))
    assert first.status == "succeeded", first.errors
    assert (
        count(db, "select count(*) from core.hearings where source_key like %s", f"{PREFIX}%") == 1
    )
    key = f"{PREFIX}{FIRST}"
    assert hearing(db, key)[0] == "scheduled"
    assert hearing(db, key)[1] == datetime(2026, 12, 10, 11, 0, tzinfo=hearings.ZONE)
    stored = count(db, "select count(*) from ingest.raw_objects")

    second = run(db, raw, routes(FIRST), NOW + timedelta(minutes=5))
    assert second.status == "succeeded", second.errors
    assert count(db, "select count(*) from core.hearings") == 1
    assert count(db, "select count(*) from ingest.raw_objects") == stored
    assert count(db, "select count(*) from core.bill_events") == 0


def test_a_dropped_future_meeting_is_cancelled(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    run(db, raw, routes(FIRST))
    key = f"{PREFIX}{FIRST}"
    assert hearing(db, key)[0] == "scheduled"
    result = run(db, raw, routes(OTHER), NOW + timedelta(hours=1))
    assert result.status == "succeeded", result.errors
    assert hearing(db, key)[0] == "cancelled"


def test_a_past_meeting_is_left_alone(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    later = datetime(2026, 12, 15, 15, tzinfo=UTC)
    run(db, raw, routes(FIRST), later)
    key = f"{PREFIX}{FIRST}"
    assert hearing(db, key)[0] == "scheduled"
    result = run(db, raw, routes(OTHER), later + timedelta(hours=1))
    assert result.status == "succeeded", result.errors
    assert hearing(db, key)[0] == "scheduled"


def test_the_backfill_writes_no_events_and_runs_once(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    first = run(db, raw, routes(FIRST), NOW, kind="backfill")
    assert first is not None and first.status == "succeeded", first and first.errors
    assert count(db, "select count(*) from core.bill_events") == 0
    assert count(db, "select count(*) from core.hearings") == 1
    stored = count(db, "select count(*) from ingest.raw_objects")

    again = run(db, raw, ReplayHttp({}), NOW, kind="backfill")
    assert again is not None and again.status == "succeeded", again and again.errors
    assert count(db, "select count(*) from ingest.raw_objects") == stored
    assert count(db, "select count(*) from core.bill_events") == 0
