"""K-547 Indiana committee meetings from the IGA API (decision 0597).

The payloads come from tests/fixtures/in_iga_hearings, recorded once with the production key
(the key is not in them) on 2026-12-05; no test calls the API (rule 14). The list fixtures are
trimmed to the meetings a case needs.

Checked here: a Senate Judiciary meeting is stored with its chamber, linked committee, local
date, room and the SB 0011 on its agenda; a cancelled listing is stored cancelled; an interim
meeting with a blank chamber is the joint chamber; the same payloads twice write nothing; the
backfill writes no events and no deliveries and resumes through its cursor; a missing key skips
Indiana without failing; no stored raw URL or body holds the key.
"""

from __future__ import annotations

import gzip
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from fast.kit import Recorded, ReplayHttp, assert_idempotent, count, run_events
from kestrel_ingest.adapters.in_iga import endpoints, hearings
from kestrel_ingest.adapters.in_iga import hearings_backfill as B
from kestrel_ingest.adapters.in_iga import live as L
from kestrel_ingest.adapters.in_iga.hearings import HEARINGS_SOURCE, PREFIX, ZONE
from kestrel_ingest.adapters.in_iga.live import ensure_in
from kestrel_ingest.adapters.in_iga.parse import IN
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor
from wa_wslws.conftest import HOST
from wa_wslws.conftest import conn as _conn
from wa_wslws.conftest import scratch_db as _scratch_db
from wa_wslws.conftest import store as _store

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "in_iga_hearings"
JUDICIARY = "/2025/meetings/91248192-f47e-4ed5-86e1-66877eab0520"
TASK_FORCE = "/2025/meetings/d6faa969-70f9-4c70-91a0-5d76bd588693"
CANCELLED = "/2026/meetings/d99ff0fc-3cb6-4b7f-9c64-1b465cb629e4"
NOW_BEFORE = datetime(2025, 1, 5, 15, 0, tzinfo=UTC)  # 10 AM in Indianapolis
NOW_AFTER = datetime(2025, 1, 10, 15, 0, tzinfo=UTC)  # 10 AM in Indianapolis
NOW_OCT = datetime(2025, 10, 20, 15, 0, tzinfo=UTC)  # 11 AM in Indianapolis
NOW_2026 = datetime(2026, 1, 25, 15, 0, tzinfo=UTC)  # 10 AM in Indianapolis

_FIXTURES = (_conn, _scratch_db, _store)


@pytest.fixture()
def conn(request: pytest.FixtureRequest) -> Any:
    return request.getfixturevalue("_conn")


@pytest.fixture()
def store(request: pytest.FixtureRequest) -> LocalRawStore:
    return request.getfixturevalue("_store")


@pytest.fixture()
def scratch_db(request: pytest.FixtureRequest) -> str:
    return request.getfixturevalue("_scratch_db")


def meetings(session: str, links: list[str]) -> bytes:
    """The recorded session list cut to these links, as a source that dropped the rest."""
    body = json.loads(gzip.decompress((FIXTURES / f"meetings-{session}.json.gz").read_bytes()))
    kept = [item for item in body["items"] if item.get("link") in links]
    return json.dumps({"itemCount": len(kept), "items": kept}).encode()


def routes(sessions: dict[str, list[tuple[str, str]]]) -> dict[str, Recorded]:
    out: dict[str, Recorded] = {}
    for session, rows in sessions.items():
        out[endpoints.meetings(session)] = Recorded(meetings(session, [r[0] for r in rows]))
        for link, fixture in rows:
            out[endpoints.absolute(link)] = Recorded((FIXTURES / fixture).read_bytes())
    return out


def run(
    conn: Any,
    store: LocalRawStore,
    recorded: dict[str, Recorded],
    now: datetime,
    *,
    kind: str = "live",
) -> Any:
    today = now.astimezone(ZONE).date()
    return hearings.run_cycle(
        conn,
        ReplayHttp(recorded),
        store,
        kind=kind,
        now=now,
        today=today,  # type: ignore[arg-type]
    )


def seed(conn: Any) -> None:
    ensure_in(conn, "2025")
    ensure_in(conn, "2026")
    cur = conn.cursor()
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = '2025'",
        (IN,),
    )
    session = cur.fetchone()[0]
    cur.execute(
        "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
        " base_number, identifier, title, stage, content_hash, changed_at)"
        " values (%s, %s, 'in-upper', 'SB', 11, 'SB 11', 'Social media access', 'in_committee',"
        " '\\x00', now())",
        (IN, session),
    )
    # The roster comes from production; the meeting links its committee by name.
    cur.execute(
        "insert into core.committees (jurisdiction_id, chamber_id, name, source_key)"
        " values (%s, 'in-upper', 'Judiciary', 'test-roster/in-upper')",
        (IN,),
    )
    conn.commit()


def hearing(conn: Any, key: str) -> tuple[Any, ...]:
    cur = conn.cursor()
    cur.execute(
        "select h.status, h.starts_at, h.chamber_id, h.kind, h.location, h.agenda_url,"
        " c.name, h.committee_id is not null,"
        " array(select b.identifier from core.hearing_items i"
        "  join core.bills b on b.id = i.bill_id"
        "  where i.hearing_id = h.id order by i.ordinal)"
        " from core.hearings h left join core.committees c on c.id = h.committee_id"
        " where h.source_key = %s",
        (key,),
    )
    row = cur.fetchone()
    conn.commit()
    assert row is not None, key
    return tuple(row)


def deliveries(database: str) -> int:
    """app.deliveries, read as the local superuser: the normalizer cannot see the app schema."""
    admin = pg8000.dbapi.connect(host=HOST, database=database, user="kestrel", password="kestrel")
    try:
        return count(
            admin,
            "select case when to_regclass('app.deliveries') is null then 0 else (xpath('/row/c/text()', query_to_xml('select count(*) as c from app.deliveries', false, true, '')))[1]::text::int end",  # noqa: E501
        )
    finally:
        admin.close()


# --- parser --------------------------------------------------------------------------------------


def test_a_cancelled_listing_is_marked_and_a_blank_chamber_is_joint() -> None:
    found = hearings.parse_meetings(meetings("2026", [CANCELLED]), "2026")
    assert len(found) == 1
    assert found[0].cancelled is True
    session_2025 = hearings.parse_meetings(meetings("2025", [TASK_FORCE]), "2025")
    assert session_2025[0].chamber_id == "in-joint"
    assert session_2025[0].committee_name == "Government Reform Task Force"


def test_a_session_with_no_meetings_yet_lists_none() -> None:
    # Recorded 2026-12-05 from `GET /2027/meetings` before the 2027 session (K-564): one blank row
    # wrapped in `meetings`. The backfill used to stop there as a changed listing.
    body = (FIXTURES / "meetings-2027-empty.json").read_bytes()
    assert hearings.parse_meetings(body, "2027") == []


def test_a_meeting_detail_keeps_the_custom_start_and_its_bill() -> None:
    ref = hearings.parse_meetings(meetings("2025", [JUDICIARY]), "2025")[0]
    found = hearings.meeting(ref, (FIXTURES / "meeting-1.json").read_bytes(), now=NOW_AFTER)
    assert found.chamber_id == "in-upper"
    assert found.committee_name == "Judiciary"
    assert found.starts_at.astimezone(ZONE).strftime("%Y-%m-%d %H:%M") == "2025-01-08 00:00"
    assert found.location is not None and "Upon Adjournment of Session" in found.location
    assert found.status == "held"
    assert [item.bill.identifier for item in found.items if item.bill] == [
        "SB 11",
        "SB 80",
        "SB 142",
        "SB 143",
    ]


# --- live ----------------------------------------------------------------------------------------


def test_a_future_meeting_is_stored_and_alerted_once(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    recorded = routes({"2025": [(JUDICIARY, "meeting-1.json")]})
    first = run(conn, store, recorded, NOW_BEFORE)
    assert first.status == "succeeded", first.errors
    status, starts, chamber, kind, location, agenda_url, committee, linked, bills = hearing(
        conn, f"{PREFIX}91248192-f47e-4ed5-86e1-66877eab0520"
    )
    assert status == "scheduled" and kind == "committee" and chamber == "in-upper"
    assert starts.astimezone(ZONE).strftime("%Y-%m-%d %H:%M") == "2025-01-08 00:00"
    assert location is not None and "Upon Adjournment of Session" in location
    assert agenda_url == endpoints.absolute(JUDICIARY)
    assert committee == "Judiciary" and linked is True
    assert bills == ["SB 11"]
    assert run_events(conn, first.run_id) == [("SB 11", "hearing.scheduled")]

    stored = count(conn, "select count(*) from ingest.raw_objects")
    again = run(conn, store, recorded, NOW_BEFORE + timedelta(minutes=5))
    assert_idempotent(conn, again)
    assert count(conn, "select count(*) from core.hearings") == 1
    assert count(conn, "select count(*) from ingest.raw_objects") == stored


def test_an_interim_meeting_uses_the_joint_chamber(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    recorded = routes({"2025": [(TASK_FORCE, "meeting-0.json")]})
    result = run(conn, store, recorded, NOW_OCT)
    assert result.status == "succeeded", result.errors
    status, starts, chamber, kind, location, _url, committee, linked, _bills = hearing(
        conn, f"{PREFIX}d6faa969-70f9-4c70-91a0-5d76bd588693"
    )
    assert status == "scheduled" and kind == "joint_committee" and chamber == "in-joint"
    assert starts.astimezone(ZONE).strftime("%Y-%m-%d %H:%M") == "2025-11-05 13:30"
    assert location == "Senate Chamber"
    assert committee == "Government Reform Task Force" and linked is True


def test_a_cancelled_listing_is_stored_cancelled(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    # No cancelled detail was recorded: the list row carries the cancellation, and the recorded
    # detail supplies the fields the list does not (start and agenda).
    recorded = routes({"2026": [(CANCELLED, "meeting-1.json")]})
    result = run(conn, store, recorded, NOW_2026)
    assert result.status == "succeeded", result.errors
    status, _starts, chamber, _kind, _location, _url, committee, linked, _bills = hearing(
        conn, f"{PREFIX}d99ff0fc-3cb6-4b7f-9c64-1b465cb629e4"
    )
    assert status == "cancelled"
    assert chamber == "in-lower"
    assert committee == "Public Policy" and linked is True


def test_a_past_meeting_first_seen_live_tells_no_bill(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    recorded = routes({"2025": [(JUDICIARY, "meeting-1.json")]})
    result = run(conn, store, recorded, NOW_AFTER)
    assert result.status == "succeeded", result.errors
    assert hearing(conn, f"{PREFIX}91248192-f47e-4ed5-86e1-66877eab0520")[0] == "held"
    assert run_events(conn, result.run_id) == []


def test_the_live_step_is_paced_by_the_indiana_idle_pace(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    http = ReplayHttp(routes({"2025": [(JUDICIARY, "meeting-1.json")], "2026": []}))
    first = hearings.run_hearings_live(conn, http, store, now=NOW_BEFORE)
    assert first is not None and first.status == "succeeded", first and first.errors
    # Out of session (the seeded sessions are undated) and checked a minute ago: not due.
    assert (
        hearings.run_hearings_live(conn, http, store, now=NOW_BEFORE + timedelta(minutes=1)) is None
    )
    later = hearings.run_hearings_live(conn, http, store, now=NOW_BEFORE + timedelta(hours=2))
    assert later is not None and later.status == "succeeded", later and later.errors


# --- backfill ------------------------------------------------------------------------------------


def test_the_backfill_is_silent_resumable_and_idempotent(
    conn: Any, store: LocalRawStore, scratch_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(hearings, "BATCH", 1)
    seed(conn)
    recorded = routes(
        {
            "2025": [(TASK_FORCE, "meeting-0.json"), (JUDICIARY, "meeting-1.json")],
            "2026": [],
        }
    )
    first = run(conn, store, recorded, NOW_2026, kind="backfill")
    assert first.status == "succeeded", first.errors
    assert first.counts["changed"] >= 1
    assert run_events(conn, first.run_id) == []
    assert count(conn, "select count(*) from core.hearings") == 1
    state = load_cursor(conn, HEARINGS_SOURCE, IN).value
    assert state["at"] == 0 and state["index"] == 1

    second = run(conn, store, recorded, NOW_2026, kind="backfill")
    assert second.status == "succeeded", second.errors
    assert run_events(conn, second.run_id) == []
    assert count(conn, "select count(*) from core.hearings") == 2
    state = load_cursor(conn, HEARINGS_SOURCE, IN).value
    assert state["at"] == 0 and state["index"] == 2

    third = run(conn, store, recorded, NOW_2026, kind="backfill")
    assert third.status == "succeeded", third.errors
    assert run_events(conn, third.run_id) == []
    assert load_cursor(conn, HEARINGS_SOURCE, IN).value["at"] == 2
    assert deliveries(scratch_db) == 0

    again = run(conn, store, recorded, NOW_2026, kind="backfill")
    assert_idempotent(conn, again)
    assert count(conn, "select count(*) from core.hearings") == 2


# --- the key -------------------------------------------------------------------------------------


def test_a_missing_key_skips_indiana_quietly(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv(endpoints.KEY_VAR, raising=False)
    monkeypatch.setenv(endpoints.KEYS_FILE_VAR, str(tmp_path / "no-keys.env"))
    assert endpoints.api_key() is None
    assert B.main([]) == 0
    assert L.main([]) == 0


def test_no_stored_raw_url_or_body_holds_the_key(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = "k547-test-key-not-a-real-secret"
    monkeypatch.setenv(endpoints.KEY_VAR, key)
    seed(conn)
    result = run(conn, store, routes({"2025": [(JUDICIARY, "meeting-1.json")]}), NOW_BEFORE)
    assert result.status == "succeeded", result.errors
    cur = conn.cursor()
    cur.execute("select url from ingest.raw_objects where source = %s", (HEARINGS_SOURCE,))
    urls = [str(row[0]) for row in cur.fetchall()]
    conn.commit()
    assert urls
    assert all(key not in url for url in urls)
    bodies = b"".join(path.read_bytes() for path in store.root.rglob("*") if path.is_file())
    assert key.encode() not in bodies
