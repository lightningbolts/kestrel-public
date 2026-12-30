"""K-512: South Carolina committee meetings (decision 0562).

The meeting pages and agenda PDFs were recorded once from `www.scstatehouse.gov` on 2026-12-05:
`archiveweek=-2` (the joint Education Oversight meeting of December 14), `archiveweek=4` (the
Senate ESTF Advisory Panel of November 6), and `archiveweek=35` (the March 30, 2026 House
Judiciary subcommittee, whose agenda names H. 4805, H. 4679 and H. 4706). No test calls the
live source (rule 14).
"""

from __future__ import annotations

import gzip
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fast.kit import Recorded, ReplayHttp, count
from kestrel_ingest.adapters.sc_statehouse import hearings
from kestrel_ingest.adapters.sc_statehouse.hearings import HEARINGS_SOURCE, PREFIX
from kestrel_ingest.adapters.sc_statehouse.parse import SC
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.commit import commit_meeting
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor
from wa_wslws.conftest import conn as _conn  # noqa: F401  (pytest fixtures)
from wa_wslws.conftest import scratch_db  # noqa: F401  (pytest fixtures)
from wa_wslws.conftest import store as _store  # noqa: F401  (pytest fixtures)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "sc_statehouse_hearings"
NOW = datetime(2026, 12, 5, 15, 0, tzinfo=UTC)  # Saturday; the page's current week starts Nov 30
JOINT_WEEK = -2
PAST_WEEK = 4
BILL_WEEK = 35
EMPTY = "week-empty-{chamber}.html.gz"


@pytest.fixture
def db(request: pytest.FixtureRequest) -> Any:
    return request.getfixturevalue("_conn")


@pytest.fixture
def raw(request: pytest.FixtureRequest) -> LocalRawStore:
    return request.getfixturevalue("_store")  # type: ignore[no-any-return]


def page(name: str, chamber: str) -> bytes:
    return gzip.decompress((FIXTURES / f"week-{name}-{chamber}.html.gz").read_bytes())


def agenda(stem: str) -> bytes:
    return gzip.decompress((FIXTURES / f"agenda-{stem}.pdf.gz").read_bytes())


def without(path: bytes, stem: str) -> bytes:
    """The real page with one meeting's row taken out, as a test input derived from the
    recorded page (K-510's tests write a trimmed meeting list the same way)."""
    text = path.decode("utf-8", "replace")
    text = re.sub(
        r'<li style="margin:5px 0 15px.*?</li>',
        lambda m: "" if stem in m.group(0) else m.group(0),
        text,
        flags=re.S,
    )
    return text.encode()


def routes(weeks: list[int], agendas: list[str] | None = None) -> ReplayHttp:
    out: dict[str, Recorded] = {}
    for seq in weeks:
        for chamber in ("H", "S"):
            name = str(seq)
            out[hearings.page_url(chamber, seq)] = Recorded(page(name, chamber), "text/html")
    for stem in agendas or []:
        out[hearings.agenda_url(stem)] = Recorded(agenda(stem), "application/pdf")
    return ReplayHttp(out)


def seed(db: Any) -> None:
    ensure_state(db, "sc")
    cur = db.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2025-2026', '2025-2026 Regular Session',"
        " 'biennium', true, '2025-01-14', '2026-12-31')",
        (SC,),
    )
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = '2025-2026'",
        (SC,),
    )
    session = cur.fetchone()[0]
    cur.execute(
        "insert into core.committees (jurisdiction_id, chamber_id, name, classification,"
        " source_key) values (%s, 'sc-lower',"
        " 'Judiciary Domestic Relations, Business & Probate Laws Subcommittee', 'subcommittee',"
        " 'test/sc/jud')",
        (SC,),
    )
    for number in (4805, 4679, 4706):
        cur.execute(
            "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
            " base_number, identifier, title, stage, content_hash, changed_at)"
            " values (%s, %s, 'sc-lower', 'H', %s, %s, %s, 'in_committee', '\\x00', now())",
            (SC, session, number, f"H {number}", f"Title of H {number}"),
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


# --- parse -------------------------------------------------------------------------------------


def test_the_joint_meeting_page_names_its_meeting() -> None:
    found = hearings.parse_page(page("-2", "H"), "H")
    assert len(found) == 1
    ref = found[0]
    assert ref.stem == "126j16697"
    assert ref.committee == "SC Education Oversight Full Committee"
    assert ref.chamber_id is None
    assert ref.day == date(2026, 12, 14)
    assert ref.starts_at == datetime(2026, 12, 14, 13, 0, tzinfo=hearings.ZONE)
    assert ref.location == "Blatt Room 433"
    assert ref.status == "scheduled"


def test_a_session_week_marks_a_revised_meeting_and_keeps_the_committee() -> None:
    found = hearings.parse_page(page("35", "H"), "H")
    assert len(found) == 21
    revised = [r for r in found if r.stem == "126h16264"][0]
    assert revised.status == "changed"
    assert revised.committee == (
        "Judiciary Domestic Relations, Business & Probate Laws Subcommittee"
    )
    assert revised.chamber_id == "sc-lower"


def test_an_agenda_pdf_names_its_bills() -> None:
    items = hearings.agenda_items(agenda("126h16284"))
    assert [i.bill.identifier for i in items if i.bill] == ["H 4805", "H 4679", "H 4706"]


# --- database ----------------------------------------------------------------------------------


def test_a_live_run_writes_the_meeting_and_the_second_writes_nothing(
    db: Any, raw: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(hearings, "LIVE_WEEKS", (JOINT_WEEK,))
    seed(db)
    first = run(db, raw, routes([JOINT_WEEK], ["126j16697"]))
    assert first.status == "succeeded", first.errors
    assert (
        count(db, "select count(*) from core.hearings where source_key like %s", f"{PREFIX}%") == 1
    )
    key = f"{PREFIX}2026-12-14:126j16697"
    found = hearing(db, key)
    assert found[0] == "scheduled"
    assert found[1] == datetime(2026, 12, 14, 13, 0, tzinfo=hearings.ZONE)
    stored = count(db, "select count(*) from ingest.raw_objects")

    second = run(db, raw, routes([JOINT_WEEK], ["126j16697"]), NOW + timedelta(minutes=5))
    assert second.status == "succeeded", second.errors
    assert count(db, "select count(*) from core.hearings") == 1
    assert count(db, "select count(*) from ingest.raw_objects") == stored
    assert count(db, "select count(*) from core.bill_events") == 0


def test_a_dropped_future_meeting_is_cancelled(
    db: Any, raw: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(hearings, "LIVE_WEEKS", (JOINT_WEEK,))
    seed(db)
    run(db, raw, routes([JOINT_WEEK], ["126j16697"]))
    key = f"{PREFIX}2026-12-14:126j16697"
    assert hearing(db, key)[0] == "scheduled"
    empty = ReplayHttp(
        {
            hearings.page_url(chamber, JOINT_WEEK): Recorded(
                without(page("-2", chamber), "126j16697"), "text/html"
            )
            for chamber in ("H", "S")
        }
    )
    result = run(db, raw, empty, NOW + timedelta(hours=1))
    assert result.status == "succeeded", result.errors
    assert hearing(db, key)[0] == "cancelled"


def test_a_past_meeting_is_left_alone(
    db: Any, raw: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(hearings, "LIVE_WEEKS", (PAST_WEEK,))
    seed(db)
    run(db, raw, routes([PAST_WEEK], ["126s16671"]))
    key = f"{PREFIX}2026-11-02:126s16671"
    assert hearing(db, key)[0] == "scheduled"
    empty = ReplayHttp(
        {
            hearings.page_url(chamber, PAST_WEEK): Recorded(
                without(page(str(PAST_WEEK), chamber), "126s16671"), "text/html"
            )
            for chamber in ("H", "S")
        }
    )
    result = run(db, raw, empty, NOW + timedelta(hours=1))
    assert result.status == "succeeded", result.errors
    assert hearing(db, key)[0] == "scheduled"


def test_an_agenda_links_its_bills(db: Any) -> None:
    seed(db)
    found = [ref for ref in hearings.parse_page(page("35", "H"), "H") if ref.stem == "126h16284"][0]
    meeting = hearings.meeting(found, hearings.agenda_items(agenda("126h16284")))
    commit_meeting(
        db.cursor(),
        meeting,
        jurisdiction_id=SC,
        timezone=hearings.TZ,
        source=hearings.SOURCE,
        raw_object_id=None,
        run_id=seed_run(db),
        live=False,
    )
    db.commit()
    assert hearing(db, meeting.source_key)[3] == ["H 4805", "H 4679", "H 4706"]


def seed_run(db: Any) -> int:
    cur = db.cursor()
    cur.execute(
        "insert into ingest.runs (adapter, kind, status, started_at, code_version) values"
        " (%s, 'backfill', 'running', now(), 'test') returning id",
        (hearings.HEARINGS_SOURCE,),
    )
    run_id = int(cur.fetchone()[0])
    db.commit()
    return run_id


def test_the_backfill_writes_no_events_and_resumes(
    db: Any, raw: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(hearings, "BATCH", 1)
    seed(db)
    save_cursor(db, HEARINGS_SOURCE, SC, Cursor({"next_week": PAST_WEEK}))
    first = run(db, raw, routes([PAST_WEEK], ["126s16671"]), NOW, kind="backfill")
    assert first is not None and first.status == "succeeded", first and first.errors
    assert count(db, "select count(*) from core.bill_events") == 0
    assert count(db, "select count(*) from core.hearings") == 1
    assert load_cursor(db, HEARINGS_SOURCE, SC).value["next_week"] == PAST_WEEK + 1
    stored = count(db, "select count(*) from ingest.raw_objects")

    state = load_cursor(db, HEARINGS_SOURCE, SC).value
    state["next_week"] = PAST_WEEK
    save_cursor(db, HEARINGS_SOURCE, SC, Cursor(state))
    again = run(db, raw, routes([PAST_WEEK], ["126s16671"]), NOW, kind="backfill")
    assert again is not None and again.status == "succeeded", again and again.errors
    assert count(db, "select count(*) from ingest.raw_objects") == stored
    assert count(db, "select count(*) from core.bill_events") == 0


# --- one meeting on two pages (K-620, decision 0645) ---------------------------------------------
#
# A week's page can also list the next week's meetings: on 2026-12-07 production held South
# Carolina's December 8 and 9 meetings twice, keyed once by the November 30 page and once by the
# December 7 page. The input below is the recorded December 14 page relabeled as the week before,
# so the joint meeting of December 14 is listed on two weeks' pages, as the source did.

LISTING_WEEK = -1


def relabeled(body: bytes) -> bytes:
    """The recorded December 14 page with the heading of the week before."""
    text = body.decode("utf-8", "replace")
    assert "Week of December 14, 2026" in text
    return text.replace("Week of December 14, 2026", "Week of December 7, 2026").encode()


def two_pages(*, drop_from: tuple[int, ...] = (), fail: int | None = None) -> ReplayHttp:
    out: dict[str, Recorded] = {}
    for seq in (LISTING_WEEK, JOINT_WEEK):
        for chamber in ("H", "S"):
            body = page("-2", chamber)
            if seq == LISTING_WEEK:
                body = relabeled(body)
            if seq in drop_from:
                body = without(body, "126j16697")
            out[hearings.page_url(chamber, seq)] = (
                Recorded(b"", "text/html", status=503)
                if seq == fail
                else Recorded(body, "text/html")
            )
    out[hearings.agenda_url("126j16697")] = Recorded(agenda("126j16697"), "application/pdf")
    return ReplayHttp(out)


def test_a_meeting_on_two_weeks_pages_is_stored_once_under_its_own_week(
    db: Any, raw: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(hearings, "LIVE_WEEKS", (LISTING_WEEK, JOINT_WEEK))
    seed(db)
    result = run(db, raw, two_pages())
    assert result.status == "succeeded", result.errors
    assert count(db, "select count(*) from core.hearings") == 1
    assert hearing(db, f"{PREFIX}2026-12-14:126j16697")[0] == "scheduled"
    assert hearing(db, f"{PREFIX}2026-12-07:126j16697") == ()


def test_the_key_is_the_meetings_week_not_the_pages() -> None:
    refs = hearings.parse_page(relabeled(page("-2", "S")), "S")
    joint = [r for r in refs if r.stem == "126j16697"][0]
    assert joint.week == date(2026, 12, 7)
    assert joint.source_key == f"{PREFIX}2026-12-14:126j16697"


def test_a_meeting_one_page_still_lists_is_not_cancelled(
    db: Any, raw: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(hearings, "LIVE_WEEKS", (LISTING_WEEK, JOINT_WEEK))
    seed(db)
    run(db, raw, two_pages())
    key = f"{PREFIX}2026-12-14:126j16697"
    result = run(db, raw, two_pages(drop_from=(JOINT_WEEK,)), NOW + timedelta(hours=1))
    assert result.status == "succeeded", result.errors
    assert hearing(db, key)[0] == "scheduled"

    gone = run(db, raw, two_pages(drop_from=(LISTING_WEEK, JOINT_WEEK)), NOW + timedelta(hours=2))
    assert gone.status == "succeeded", gone.errors
    assert hearing(db, key)[0] == "cancelled"


def test_a_failed_page_cancels_nothing(
    db: Any, raw: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(hearings, "LIVE_WEEKS", (LISTING_WEEK, JOINT_WEEK))
    seed(db)
    run(db, raw, two_pages())
    key = f"{PREFIX}2026-12-14:126j16697"
    run(db, raw, two_pages(drop_from=(JOINT_WEEK,), fail=LISTING_WEEK), NOW + timedelta(hours=1))
    assert hearing(db, key)[0] == "scheduled"


def test_a_row_under_the_old_page_week_key_is_not_cancelled(
    db: Any, raw: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Production holds rows keyed by the listing page's week. While the agenda is still listed,
    the new key must not make the run cancel them and alert their bills."""
    monkeypatch.setattr(hearings, "LIVE_WEEKS", (LISTING_WEEK, JOINT_WEEK))
    seed(db)
    run(db, raw, two_pages())
    old = f"{PREFIX}2026-12-07:126j16697"
    cur = db.cursor()
    cur.execute(
        "insert into core.hearings (jurisdiction_id, chamber_id, committee_id, kind, starts_at,"
        " location, status, agenda_url, source_key, content_hash, raw_object_id, last_run_id)"
        " select jurisdiction_id, chamber_id, committee_id, kind, starts_at, location, status,"
        " agenda_url, %s, content_hash, raw_object_id, last_run_id from core.hearings"
        " where source_key = %s",
        (old, f"{PREFIX}2026-12-14:126j16697"),
    )
    db.commit()
    result = run(db, raw, two_pages(), NOW + timedelta(hours=1))
    assert result.status == "succeeded", result.errors
    assert hearing(db, old)[0] == "scheduled"
    assert count(db, "select count(*) from core.bill_events") == 0
