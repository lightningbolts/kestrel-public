"""K-510: Georgia committee meetings (decision 0560).

The meetings answers were recorded once from `www.legis.ga.gov/api/meetings` on 2026-12-05:
the three upcoming meetings of December 2026 and one February 10, 2026 House meeting with its
agenda PDF. No test calls the live source (rule 14). The API token is answered by ReplayHttp at
the fixed clock the test gives `GeorgiaClient`.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fast.kit import Recorded, ReplayHttp, count
from kestrel_ingest.adapters.ga_legis import api, hearings
from kestrel_ingest.adapters.ga_legis.hearings import HEARINGS_SOURCE, PREFIX, agenda_url
from kestrel_ingest.adapters.ga_legis.parse import GA
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import save_cursor
from wa_wslws.conftest import conn as _conn  # noqa: F401  (pytest fixtures)
from wa_wslws.conftest import scratch_db  # noqa: F401  (pytest fixtures)
from wa_wslws.conftest import store as _store  # noqa: F401  (pytest fixtures)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "ga_legis_hearings"
NOW = datetime(2026, 12, 1, 15, 0, tzinfo=UTC)  # 10 AM in Atlanta


_UPCOMING = json.loads((FIXTURES / "meetings-2026-12.json").read_text())
URBAN = f"{PREFIX}" + [r["id"] for r in _UPCOMING if "Urban" in r["subject"]][0]
ENERGY = (
    f"{PREFIX}" + json.loads((FIXTURES / "meetings-2026-02-10-energy.json").read_text())[0]["id"]
)


@pytest.fixture
def db(request: pytest.FixtureRequest) -> Any:
    return request.getfixturevalue("_conn")


@pytest.fixture
def raw(request: pytest.FixtureRequest) -> LocalRawStore:
    return request.getfixturevalue("_store")  # type: ignore[no-any-return]


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def entries(name: str) -> list[dict[str, Any]]:
    return json.loads(fixture(name))  # type: ignore[no-any-return]


def pdfs(rows: list[dict[str, Any]], name: str) -> dict[str, Recorded]:
    out: dict[str, Recorded] = {}
    for i, row in enumerate(rows):
        if row.get("agendaUri"):
            out[agenda_url(str(row["agendaUri"]))] = Recorded(
                fixture(name.format(i)), "application/pdf"
            )
    return out


def routes(
    start: date = date(2026, 12, 1),
    end: date = date(2027, 1, 30),
    meetings: str = "meetings-2026-12.json",
    pdf_name: str = "agenda-2026-12-{0}.pdf",
) -> ReplayHttp:
    rows = entries(meetings)
    return ReplayHttp(
        {
            api.token_url(0): Recorded(b'"token"', "application/json"),
            hearings.meetings_url(start, end): Recorded(fixture(meetings), "application/json"),
            **pdfs(rows, pdf_name),
        }
    )


class Headers:
    """ReplayHttp with the bearer header GeorgiaClient sends, which ReplayHttp ignores."""

    def __init__(self, http: ReplayHttp) -> None:
        self.http = http

    def get(self, url: str, **_: Any) -> Any:
        return self.http.get(url)


def seed(db: Any) -> None:
    ensure_state(db, "ga")
    cur = db.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2025_26', '2025-2026 Regular Session',"
        " 'biennium', true, '2025-01-13', '2026-12-31')",
        (GA,),
    )
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = '2025_26'",
        (GA,),
    )
    session = cur.fetchone()[0]
    for number in (641, 1133):
        cur.execute(
            "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
            " base_number, identifier, title, stage, content_hash, changed_at)"
            " values (%s, %s, 'ga-lower', 'HB', %s, %s, %s, 'in_committee', '\\x00', now())",
            (GA, session, number, f"HB {number}", f"Title of HB {number}"),
        )
    cur.execute(
        "insert into core.committees (jurisdiction_id, chamber_id, name, classification,"
        " source_key) values (%s, 'ga-lower',"
        " 'ENERGY, UTILITES AND TELECOMMUNICATIONS', 'committee', 'test/ga/energy')",
        (GA,),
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
        Headers(http),
        raw,
        kind=kind,  # type: ignore[arg-type]
        now=now,
        today=today,
        floors=date(2025, 1, 1),
        clock=lambda: 0.0,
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


def test_the_meetings_answer_names_the_meetings_and_agendas() -> None:
    found = hearings.parse_meetings(fixture("meetings-2026-12.json"))
    assert len(found) == 3
    urban = [r for r in found if r.source_key == URBAN][0]
    assert urban.committee == "Urban Affairs"
    assert urban.starts_at == datetime(2026, 12, 14, 12, 0, tzinfo=hearings.ZONE)
    assert urban.chamber_id == "ga-upper"
    assert urban.location == "Douglasville, GA"
    assert urban.agenda_url == agenda_url(
        "https://www.legis.ga.gov/api/document/agendas/senate/UAAgenda12.15.26.pdf"
    )


def test_an_agenda_pdf_names_its_bills() -> None:
    found = hearings.parse_meetings(fixture("meetings-2026-02-10-energy.json"))
    ref = found[0]
    meeting = hearings.meeting(ref, fixture("agenda-2026-02-10-energy.pdf"))
    assert meeting.session_identifier == "2025_26"
    assert meeting.chamber_id == "ga-lower"
    assert [i.bill.identifier for i in meeting.items if i.bill] == ["HB 641", "HB 1133"]


# --- database ----------------------------------------------------------------------------------


def test_a_live_run_writes_the_meetings_and_the_second_writes_nothing(
    db: Any, raw: LocalRawStore
) -> None:
    seed(db)
    first = run(db, raw, routes())
    assert first.status == "succeeded", first.errors
    assert (
        count(
            db,
            "select count(*) from core.hearings where source_key like %s",
            f"{PREFIX}%",
        )
        == 3
    )
    assert hearing(db, URBAN)[0] == "scheduled"
    assert hearing(db, URBAN)[1] == datetime(2026, 12, 14, 12, 0, tzinfo=hearings.ZONE)
    stored = count(db, "select count(*) from ingest.raw_objects")

    second = run(db, raw, routes(), NOW + timedelta(minutes=5))
    assert second.status == "succeeded", second.errors
    assert count(db, "select count(*) from core.hearings") == 3
    assert count(db, "select count(*) from ingest.raw_objects") == stored
    assert count(db, "select count(*) from core.bill_events") == 0


def test_a_dropped_future_meeting_is_cancelled(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    urban = [row for row in entries("meetings-2026-12.json") if f"{PREFIX}{row['id']}" == URBAN][0]
    joint = [row for row in entries("meetings-2026-12.json") if "Joint" in row["subject"]][0]
    only_urban = "meetings-only-urban.json"
    only_joint = "meetings-only-joint.json"
    (FIXTURES / only_urban).write_text(json.dumps([urban]))
    (FIXTURES / only_joint).write_text(json.dumps([joint]))
    try:
        first_now = datetime(2026, 12, 13, 15, 0, tzinfo=UTC)
        first = run(
            db,
            raw,
            routes(
                start=first_now.date(),
                end=first_now.date() + timedelta(days=60),
                meetings=only_urban,
                pdf_name="agenda-2026-12-0.pdf",
            ),
            first_now,
        )
        assert first.status == "succeeded", first.errors
        assert hearing(db, URBAN)[0] == "scheduled"
        second_now = datetime(2026, 12, 13, 16, 0, tzinfo=UTC)
        second = run(
            db,
            raw,
            routes(
                start=second_now.date(),
                end=second_now.date() + timedelta(days=60),
                meetings=only_joint,
                pdf_name="agenda-2026-12-2.pdf",
            ),
            second_now,
        )
        assert second.status == "succeeded", second.errors
        assert hearing(db, URBAN)[0] == "cancelled"
    finally:
        (FIXTURES / only_urban).unlink(missing_ok=True)
        (FIXTURES / only_joint).unlink(missing_ok=True)


def test_a_past_meeting_is_left_alone(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    urban = [row for row in entries("meetings-2026-12.json") if f"{PREFIX}{row['id']}" == URBAN][0]
    joint = [row for row in entries("meetings-2026-12.json") if "Joint" in row["subject"]][0]
    only_urban = "meetings-only-urban.json"
    only_joint = "meetings-only-joint.json"
    (FIXTURES / only_urban).write_text(json.dumps([urban]))
    (FIXTURES / only_joint).write_text(json.dumps([joint]))
    try:
        first_now = datetime(2026, 12, 15, 15, 0, tzinfo=UTC)
        run(
            db,
            raw,
            routes(
                start=first_now.date(),
                end=first_now.date() + timedelta(days=60),
                meetings=only_urban,
                pdf_name="agenda-2026-12-0.pdf",
            ),
            first_now,
        )
        assert hearing(db, URBAN)[0] == "scheduled"
        second_now = datetime(2026, 12, 16, 15, 0, tzinfo=UTC)
        result = run(
            db,
            raw,
            routes(
                start=second_now.date(),
                end=second_now.date() + timedelta(days=60),
                meetings=only_joint,
                pdf_name="agenda-2026-12-2.pdf",
            ),
            second_now,
        )
        assert result.status == "succeeded", result.errors
        assert hearing(db, URBAN)[0] == "scheduled"
    finally:
        (FIXTURES / only_urban).unlink(missing_ok=True)
        (FIXTURES / only_joint).unlink(missing_ok=True)


def test_the_backfill_writes_no_events_links_bills_and_resumes(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    save_cursor(
        db,
        HEARINGS_SOURCE,
        GA,
        Cursor({"month": "2026-02-01", "through": "2026-02-01"}),
    )
    http = routes(
        start=date(2026, 2, 1),
        end=date(2026, 2, 28),
        meetings="meetings-2026-02-10-energy.json",
        pdf_name="agenda-2026-02-10-energy.pdf",
    )
    first = run(db, raw, http, now=datetime(2026, 12, 5, 15, tzinfo=UTC), kind="backfill")
    assert first is not None and first.status == "succeeded", first and first.errors
    assert count(db, "select count(*) from core.bill_events") == 0
    assert hearing(db, ENERGY)[0] == "scheduled"
    assert hearing(db, ENERGY)[2] == "ENERGY, UTILITES AND TELECOMMUNICATIONS"
    assert hearing(db, ENERGY)[3] == ["HB 641", "HB 1133"]
    stored = count(db, "select count(*) from ingest.raw_objects")

    again = run(db, raw, ReplayHttp({}), now=datetime(2026, 12, 5, 15, tzinfo=UTC), kind="backfill")
    assert again is not None and again.status == "succeeded", again and again.errors
    assert count(db, "select count(*) from ingest.raw_objects") == stored


def test_an_agenda_link_without_a_host_is_dropped_not_fatal() -> None:
    # One 2025 meeting's agendaUri named no host, and the backfill died building ':///robots.txt'.
    assert agenda_url("") is None
    assert agenda_url("   ") is None
    assert agenda_url("mailto:clerk@example.org") is None
    assert (
        agenda_url("/api/document/agenda.pdf") == "https://www.legis.ga.gov/api/document/agenda.pdf"
    )
    assert agenda_url("https://www.legis.ga.gov/a b.pdf") == "https://www.legis.ga.gov/a%20b.pdf"


# --- one meeting listed twice (K-622, decision 0647) -------------------------------------------
#
# Recorded 2026-12-07 from `meetings?startDate=2025-02-18&endDate=2025-02-20`: the four rows that
# start at 5 PM on February 18, 2025. The API lists the Game, Fish and Parks meeting and the
# Retirement meeting twice each, under two calendar item ids (the copy adds the video link).
# Production held both copies of 32 such meetings.

COPIES = "meetings-2025-02-18-copies.json"
COPIES_NOW = datetime(2025, 2, 10, 15, 0, tzinfo=UTC)


def copies_routes(meetings: str = COPIES) -> ReplayHttp:
    rows = entries(COPIES)
    agendas = {str(r["agendaUri"]) for r in rows}
    pdf = {
        uri: f"agenda-2025-02-18-copies-{0 if 'Retirement' in uri else 1}.pdf" for uri in agendas
    }
    today = COPIES_NOW.date()
    return ReplayHttp(
        {
            api.token_url(0): Recorded(b'"token"', "application/json"),
            hearings.meetings_url(today, today + timedelta(days=hearings.LIVE_DAYS)): Recorded(
                fixture(meetings), "application/json"
            ),
            **{
                agenda_url(uri): Recorded(fixture(name), "application/pdf")
                for uri, name in pdf.items()
            },
        }
    )


def ids(subject: str) -> list[str]:
    return sorted(f"{PREFIX}{r['id']}" for r in entries(COPIES) if r["subject"].startswith(subject))


def test_a_meeting_listed_under_two_ids_is_one_meeting_under_the_smaller() -> None:
    found = hearings.parse_meetings(fixture(COPIES))
    assert sorted(r.source_key for r in found) == sorted([ids("GAME")[0], ids("RETIREMENT")[0]])
    assert hearings.listed_keys(fixture(COPIES)) == set(ids("GAME") + ids("RETIREMENT"))
    # The answer's order does not choose the key.
    reordered = json.dumps(list(reversed(entries(COPIES)))).encode()
    assert {r.source_key for r in hearings.parse_meetings(reordered)} == {
        r.source_key for r in found
    }


def test_a_live_run_stores_a_copied_meeting_once(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    result = run(db, raw, copies_routes(), COPIES_NOW)
    assert result.status == "succeeded", result.errors
    assert count(db, "select count(*) from core.hearings") == 2
    assert hearing(db, ids("GAME")[0])[0] == "scheduled"
    assert hearing(db, ids("GAME")[1]) == ()


def test_a_row_stored_under_the_copys_id_is_not_cancelled(db: Any, raw: LocalRawStore) -> None:
    """Production holds rows under both ids. While the source lists the copy, the run must not
    read the copy's row as a dropped meeting and alert its bills."""
    seed(db)
    run(db, raw, copies_routes(), COPIES_NOW)
    copy = ids("GAME")[1]
    cur = db.cursor()
    cur.execute(
        "insert into core.hearings (jurisdiction_id, session_id, chamber_id, committee_id, kind,"
        " starts_at, location, status, agenda_url, source_key, content_hash, raw_object_id,"
        " last_run_id) select jurisdiction_id, session_id, chamber_id, committee_id, kind,"
        " starts_at, location, status, agenda_url, %s, content_hash, raw_object_id, last_run_id"
        " from core.hearings where source_key = %s",
        (copy, ids("GAME")[0]),
    )
    db.commit()
    again = run(db, raw, copies_routes(), COPIES_NOW + timedelta(hours=1))
    assert again.status == "succeeded", again.errors
    assert hearing(db, copy)[0] == "scheduled"
    assert count(db, "select count(*) from core.bill_events") == 0
