"""K-546: New York Senate committee meetings from Open Legislation (decision 0600).

The meeting list, the empty window and the housing agenda were recorded once from the Open
Legislation API v3 (2026-12-05); no test calls the live source (rule 14). The API needs the free
legislature-issued `NEW_YORK_API_KEY` (decision 0045), so the routes use the test key and every
stored URL is checked to hold no key.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from zoneinfo import ZoneInfo

import pg8000.dbapi
import pytest
from fast.kit import Recorded, ReplayHttp, count
from kestrel_ingest.adapters.ny_nysenate import endpoints, senate_meetings
from kestrel_ingest.adapters.ny_nysenate.parse import NY, TZ
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import finish_run, load_cursor, save_cursor, start_run
from wa_wslws.conftest import HOST, conn, scratch_db, store  # noqa: F401  (pytest fixtures)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "ny_nysenate" / "senate-agendas"
KEY = "test-key"
ZONE = ZoneInfo(TZ)
NOW = datetime(2025, 3, 4, 14, 0, tzinfo=UTC)  # 9 AM in Albany
TODAY = date(2025, 3, 4)
START, END = date(2025, 2, 25), date(2025, 3, 25)
HOUSING = "Housing, Construction And Community Development"
HOUSING_KEY = f"{senate_meetings.PREFIX}2025/7/{HOUSING}/-"
AGENDA_URL = endpoints.agenda(2025, 7, HOUSING)


@pytest.fixture
def db(request: pytest.FixtureRequest) -> Any:
    return request.getfixturevalue("conn")


@pytest.fixture
def raw(request: pytest.FixtureRequest) -> LocalRawStore:
    return request.getfixturevalue("store")  # type: ignore[no-any-return]


@pytest.fixture(autouse=True)
def api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """The free Senate key, as a test value; no test reads the worker's key file."""
    monkeypatch.setenv("NEW_YORK_API_KEY", KEY)
    monkeypatch.setenv("OPENSTATES_KEYS_FILE", "/nonexistent/kestrel-keys.env")


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


class KeyFreeReplay(ReplayHttp):
    """ReplayHttp with key-free fixture URLs: the client strips the key `KeyedClient` adds."""

    def get(self, url: str, **kw: Any) -> Any:
        parts = urlsplit(url)
        query = urlencode([(k, v) for k, v in parse_qsl(parts.query) if k != "key"])
        return super().get(urlunsplit((parts.scheme, parts.netloc, parts.path, query, "")), **kw)


def housing_only() -> bytes:
    """The recorded March list with only its housing meeting, so one agenda covers the list."""
    data = json.loads(fixture("meetings-2025-03-03.json"))
    items = [i for i in data["result"]["items"] if i["committeeId"]["name"] == HOUSING]
    assert len(items) == 1
    data["result"]["items"] = items
    data["result"]["size"] = len(items)
    data["total"] = len(items)
    data["offsetEnd"] = len(items)
    return json.dumps(data).encode()


def routes(body: bytes | None = None) -> ReplayHttp:
    found = housing_only() if body is None else body
    return KeyFreeReplay(
        {
            endpoints.meetings(START, END): Recorded(found),
            AGENDA_URL: Recorded(fixture("agenda-2025-7-housing.json")),
        }
    )


def seed(db: Any) -> None:
    ensure_state(db, "ny")
    cur = db.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, '2025-2026', '2025-2026 Regular Session',"
        " 'biennium', true, '2025-01-08', '2026-12-31')",
        (NY,),
    )
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = '2025-2026'",
        (NY,),
    )
    session = cur.fetchone()[0]
    for number in (595, 733):
        cur.execute(
            "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
            " base_number, identifier, title, stage, content_hash, changed_at)"
            " values (%s, %s, 'ny-upper', 'S', %s, %s, %s, 'in_committee', '\\x00', now())",
            (NY, session, number, f"S {number}", f"Title of S {number}"),
        )
    cur.execute(
        "insert into core.committees (jurisdiction_id, chamber_id, name, classification,"
        " source_key) values (%s, 'ny-upper', %s, 'committee', 'test/ny/senate-housing')",
        (NY, HOUSING),
    )
    db.commit()


def execute(
    db: Any, raw: LocalRawStore, http: ReplayHttp, work: Any, *, kind: str = "live"
) -> RunResult:
    client = fast.CountingClient(http)
    run_id = start_run(db, senate_meetings.MEETINGS_SOURCE, NY, kind)  # type: ignore[arg-type]
    ctx = RunContext(
        db,
        client,
        raw,
        run_id,
        kind,  # type: ignore[arg-type]
        NOW,
        NOW.astimezone(ZONE).date(),
        kind == "live",
    )
    try:
        work(ctx)
    except Exception:
        db.rollback()
        finish_run(db, run_id, "failed", dict(ctx.counts), ctx.errors)
        raise
    ctx.counts["requests"] = client.requests
    status = "partial" if ctx.errors else "succeeded"
    finish_run(db, run_id, status, dict(ctx.counts), ctx.errors)
    return RunResult(run_id, status, ctx.counts, ctx.errors)


def live(db: Any, raw: LocalRawStore, http: ReplayHttp) -> RunResult:
    return execute(
        db,
        raw,
        http,
        lambda ctx: senate_meetings.run(ctx, start=START, end=END),
    )


def hearing(db: Any, key: str) -> tuple[Any, ...]:
    cur = db.cursor()
    cur.execute(
        "select h.status, h.starts_at, h.location, h.chamber_id, c.name,"
        " array(select b.identifier from core.hearing_items i join core.bills b on b.id = i.bill_id"
        "  where i.hearing_id = h.id order by i.ordinal)"
        " from core.hearings h left join core.committees c on c.id = h.committee_id"
        " where h.source_key = %s",
        (key,),
    )
    row = cur.fetchone()
    db.commit()
    return tuple(row) if row is not None else ()


def deliveries(scratch_db: str) -> int:  # noqa: F811
    """app.deliveries, read as the local superuser: the normalizer cannot see the app schema."""
    admin = pg8000.dbapi.connect(host=HOST, database=scratch_db, user="kestrel", password="kestrel")
    try:
        return count(
            admin,
            "select case when to_regclass('app.deliveries') is null then 0 else (xpath('/row/c/text()', query_to_xml('select count(*) as c from app.deliveries', false, true, '')))[1]::text::int end",  # noqa: E501
        )
    finally:
        admin.close()


# --- parse -------------------------------------------------------------------------------------


def test_the_list_names_each_senate_committee_meeting() -> None:
    found = senate_meetings.parse_meetings(fixture("meetings-2025-03-03.json"))
    assert len(found) == 17
    housing = [m for m in found if m.committee == HOUSING]
    assert len(housing) == 1
    ref = housing[0]
    assert ref.source_key == HOUSING_KEY
    assert ref.session_identifier == "2025-2026"
    assert ref.starts_at == datetime(2025, 3, 3, 11, 30, tzinfo=ZONE)
    assert ref.location == "Room 511 LOB"
    assert ref.agenda_url == "https://www.nysenate.gov/legislation/agendas/2025/7"


def test_one_agenda_holds_the_bills_of_each_addendum() -> None:
    addenda = senate_meetings.parse_agenda(fixture("agenda-2025-7-housing.json"))
    items = addenda[""]
    assert len(items) == 16
    identifiers = [i.bill.identifier for i in items if i.bill is not None]  # type: ignore[union-attr]
    assert "S 595" in identifiers
    assert "S 733" in identifiers


# --- database ----------------------------------------------------------------------------------


def test_a_live_run_stores_the_meeting_its_bills_and_the_second_writes_nothing(
    db: Any, raw: LocalRawStore
) -> None:
    seed(db)
    first = live(db, raw, routes())
    assert first.status == "succeeded", first.errors
    assert count(db, "select count(*) from core.bill_events") == 0
    assert count(db, "select count(*) from core.hearings") == 1
    status, starts_at, location, chamber, committee, bills = hearing(db, HOUSING_KEY)
    assert status == "held"
    assert starts_at.astimezone(ZONE) == datetime(2025, 3, 3, 11, 30, tzinfo=ZONE)
    assert location == "Room 511 LOB"
    assert chamber == "ny-upper"
    assert committee == HOUSING
    assert "S 595" in bills and "S 733" in bills
    assert count(db, "select count(*) from ingest.raw_objects where url like %s", "%key=%") == 0
    assert count(db, "select count(*) from ingest.raw_objects where url like %s", f"%{KEY}%") == 0

    stored = count(db, "select count(*) from ingest.raw_objects")
    second = live(db, raw, routes())
    assert second.status == "succeeded", second.errors
    assert count(db, "select count(*) from core.hearings") == 1
    assert count(db, "select count(*) from ingest.raw_objects") == stored
    assert count(db, "select count(*) from core.bill_events") == 0


def test_a_backfill_writes_no_events_or_deliveries_and_resumes(
    db: Any,
    raw: LocalRawStore,
    scratch_db: str,  # noqa: F811
) -> None:
    seed(db)
    empty = fixture("meetings-2026-12.json")
    plain = {}
    for start, end in (
        (date(2025, 1, 1), date(2025, 1, 31)),
        (date(2025, 2, 1), date(2025, 2, 28)),
        (date(2025, 3, 1), TODAY),
    ):
        body = housing_only() if start.month == 3 else empty
        plain[endpoints.meetings(start, end)] = Recorded(body)
    plain[AGENDA_URL] = Recorded(fixture("agenda-2025-7-housing.json"))

    first = execute(
        db,
        raw,
        KeyFreeReplay(plain),
        lambda ctx: senate_meetings.run_backfill(ctx, floors=date(2025, 1, 1), today=TODAY),
        kind="backfill",
    )
    assert first.status == "succeeded", first.errors
    assert count(db, "select count(*) from core.hearings") == 1
    assert count(db, "select count(*) from core.bill_events") == 0
    assert deliveries(scratch_db) == 0

    stored = count(db, "select count(*) from ingest.raw_objects")
    again = execute(
        db,
        raw,
        KeyFreeReplay({}),
        lambda ctx: senate_meetings.run_backfill(ctx, floors=date(2025, 1, 1), today=TODAY),
        kind="backfill",
    )
    assert again.status == "succeeded", again.errors
    assert count(db, "select count(*) from ingest.raw_objects") == stored
    assert count(db, "select count(*) from core.bill_events") == 0


def test_a_backfill_resumes_from_its_saved_month(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    save_cursor(
        db,
        senate_meetings.MEETINGS_SOURCE,
        NY,
        Cursor({"backfill": "2025-03-01"}),
    )
    http = KeyFreeReplay(
        {
            endpoints.meetings(date(2025, 3, 1), TODAY): Recorded(housing_only()),
            AGENDA_URL: Recorded(fixture("agenda-2025-7-housing.json")),
        }
    )
    result = execute(
        db,
        raw,
        http,
        lambda ctx: senate_meetings.run_backfill(ctx, floors=date(2025, 1, 1), today=TODAY),
        kind="backfill",
    )
    assert result.status == "succeeded", result.errors
    assert count(db, "select count(*) from core.hearings") == 1
    state = load_cursor(db, senate_meetings.MEETINGS_SOURCE, NY).value
    assert state["backfill_done"] is True
    assert state["backfill"] is None


def test_a_missing_key_skips_the_senate_part(
    db: Any, raw: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("NEW_YORK_API_KEY", raising=False)
    monkeypatch.setenv("OPENSTATES_KEYS_FILE", "/nonexistent/kestrel-keys.env")
    result = live(db, raw, KeyFreeReplay({}))
    assert result.status == "succeeded", result.errors
    assert result.counts["requests"] == 0
    assert count(db, "select count(*) from core.hearings") == 0
    assert count(db, "select count(*) from ingest.raw_objects") == 0


# --- addenda that revise a meeting (K-622, decision 0647) ----------------------------------------
#
# The Senate posts a change to a meeting as an addendum: on agenda 7 of 2025 the Health and
# Agriculture meetings moved from noon to 11:45 (addenda A and C) and the Corporations meeting was
# postponed (addendum B). Production stored each notice as a meeting of its own beside the
# original, which kept its old time and read as held. The Health and Corporations agendas were
# recorded on 2026-12-07 on the worker, with the key, which neither answer holds.

HEALTH = "Health"
CORPORATIONS = "Corporations, Authorities And Commissions"


def key(committee: str, addendum: str = "-") -> str:
    return f"{senate_meetings.PREFIX}2025/7/{committee}/{addendum}"


def only(committee: str) -> bytes:
    """The recorded March list with only one committee's rows: its meeting and its notice."""
    data = json.loads(fixture("meetings-2025-03-03.json"))
    items = [i for i in data["result"]["items"] if i["committeeId"]["name"] == committee]
    assert len(items) == 2
    data["result"]["items"] = items
    data["result"]["size"] = data["total"] = data["offsetEnd"] = len(items)
    return json.dumps(data).encode()


def notice_routes(committee: str, agenda: str) -> ReplayHttp:
    return KeyFreeReplay(
        {
            endpoints.meetings(START, END): Recorded(only(committee)),
            endpoints.agenda(2025, 7, committee): Recorded(fixture(agenda)),
        }
    )


def folded() -> dict[str, senate_meetings.Folded]:
    groups: dict[str, list[senate_meetings.SenateMeeting]] = {}
    for ref in senate_meetings.parse_meetings(fixture("meetings-2025-03-03.json")):
        groups.setdefault(ref.group, []).append(ref)
    return {f.ref.source_key: f for rows in groups.values() for f in senate_meetings.fold(rows)}


def test_a_notice_addendum_revises_the_meeting_it_names() -> None:
    found = folded()
    assert len(found) == 14  # 17 listed rows, 3 of them notices
    health = found[key(HEALTH)]
    assert health.addenda == ("", "A")
    assert health.ref.starts_at == datetime(2025, 3, 4, 11, 45, tzinfo=ZONE)
    assert health.ref.location == "Room 124 CAP"
    assert not health.cancelled
    assert key(HEALTH, "A") not in found
    assert found[key("Agriculture")].ref.starts_at == datetime(2025, 3, 4, 11, 45, tzinfo=ZONE)
    corporations = found[key(CORPORATIONS)]
    assert corporations.cancelled
    assert corporations.ref.starts_at == datetime(2025, 3, 4, 10, 30, tzinfo=ZONE)
    # An off-the-floor addendum with no notice is a meeting of its own.
    assert found[key("Rules", "D")].addenda == ("D",)


def test_a_live_run_stores_a_moved_meeting_once_at_its_new_time(
    db: Any, raw: LocalRawStore
) -> None:
    seed(db)
    result = live(db, raw, notice_routes(HEALTH, "agenda-2025-7-health.json"))
    assert result.status == "succeeded", result.errors
    assert count(db, "select count(*) from core.hearings") == 1
    status, starts_at, location, *_ = hearing(db, key(HEALTH))
    assert status == "scheduled"
    assert starts_at.astimezone(ZONE) == datetime(2025, 3, 4, 11, 45, tzinfo=ZONE)
    assert location == "Room 124 CAP"
    assert count(db, "select count(*) from core.hearing_items") == 16


def test_a_postponed_meeting_is_cancelled_not_doubled(db: Any, raw: LocalRawStore) -> None:
    seed(db)
    result = live(db, raw, notice_routes(CORPORATIONS, "agenda-2025-7-corporations.json"))
    assert result.status == "succeeded", result.errors
    assert count(db, "select count(*) from core.hearings") == 1
    assert hearing(db, key(CORPORATIONS))[0] == "cancelled"


def test_a_row_stored_under_a_notices_key_is_not_cancelled(db: Any, raw: LocalRawStore) -> None:
    """Production holds rows under the notices' keys. While the list still shows the notice, the
    run must not read its row as a dropped meeting and alert its bills."""
    seed(db)
    http = notice_routes(HEALTH, "agenda-2025-7-health.json")
    live(db, raw, http)
    cur = db.cursor()
    cur.execute(
        "insert into core.hearings (jurisdiction_id, session_id, chamber_id, committee_id, kind,"
        " starts_at, location, status, agenda_url, source_key, content_hash, raw_object_id,"
        " last_run_id) select jurisdiction_id, session_id, chamber_id, committee_id, kind,"
        " starts_at, location, status, agenda_url, %s, content_hash, raw_object_id, last_run_id"
        " from core.hearings where source_key = %s",
        (key(HEALTH, "A"), key(HEALTH)),
    )
    db.commit()
    again = live(db, raw, http)
    assert again.status == "succeeded", again.errors
    assert hearing(db, key(HEALTH, "A"))[0] == "scheduled"
    assert count(db, "select count(*) from core.bill_events") == 0
