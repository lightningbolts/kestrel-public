"""Arkansas roll calls from arkleg.state.ar.us (decision 0094), from recorded fixtures only
(AGENTS.md rule 14): parsing, vote sums, the date boundary, backfill silence, idempotency, and
change detection.

The fixtures in tests/fixtures/ar_arkleg were recorded once with
`python -m kestrel_ingest.adapters.ar_arkleg.record`: 2025 HB 1001 (passed both chambers),
HB 1220 (passed, then the House concurred in a Senate amendment), HB 1560 (failed in the House),
and 2024 fiscal session HB 1001.
"""

from __future__ import annotations

import gzip
import json
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.adapters.ar_arkleg.live import ADAPTER, AR, run_votes
from kestrel_ingest.adapters.ar_arkleg.parse import (
    bill_url,
    member_key,
    member_key_of,
    parse_bill_page,
    parse_roll_call,
    session_code,
    vote_snap,
)
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.http import Response
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.commit import counts_match
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import save_cursor
from test_k07_live_db import DB, HOST, admin_sql

from scripts.testing import scratch_db as scratch_dbs

FIXTURES = Path(__file__).parent / "fixtures" / "ar_arkleg"
BILLS = {"2025": ["HB1001", "HB1220", "HB1560"], "2024F": ["HB1001"]}
VOTES = 8  # roll calls linked from those four bill pages
# Both sessions read, with no backfill cutoff: every roll call a live run finds is new.
LIVE: dict[str, str | None] = {"2024F": None, "2025": None}


def page(session: str, name: str) -> bytes:
    return gzip.decompress((FIXTURES / session / f"{name}.html.gz").read_bytes())


# --- parsing -----------------------------------------------------------------------------------


def test_session_codes() -> None:
    assert session_code("2025") == "2025/2025R"
    assert session_code("2024F") == "2023/2024F"
    assert session_code("2024S2") == "2023/2024S2"
    assert session_code("2026S1") == "2025/2026S1"
    with pytest.raises(ValueError):
        session_code("2025-2026")


def test_member_keys_decode_the_link() -> None:
    url = "/Legislators/Detail?member=F.&#x2B;Allen&amp;ddBienniumSession=2025%2F2025R"
    assert member_key_of(url) == "f. allen" == member_key("F.%20Allen")
    assert (
        member_key_of("https://www.arkleg.state.ar.us/Legislators/Detail?member=Achor") == "achor"
    )
    assert member_key_of("https://www.arkansashouse.org/district/2") is None


def test_a_bill_page_lists_its_roll_calls_oldest_first() -> None:
    links = parse_bill_page(page("2025", "HB1220"))
    assert [(v.chamber, v.rcs, v.action) for v in links] == [
        ("House", 60, "Read the third time and passed and ordered transmitted to the Senate."),
        ("Senate", 159, "Read the third time and passed."),
        ("House", 201, "Senate amendment # 1 read and concurred in."),
    ]
    assert links[0].url.startswith("https://arkleg.state.ar.us/Bills/Votes?id=HB1220&rcs=60&")


@pytest.mark.parametrize(
    ("session", "bill", "name"),
    [
        ("2025", "HB1001", "House-29"),
        ("2025", "HB1001", "Senate-38"),
        ("2025", "HB1220", "House-60"),
        ("2025", "HB1220", "Senate-159"),
        ("2025", "HB1220", "House-201"),
        ("2025", "HB1560", "House-574"),
        ("2024F", "HB1001", "House-1275"),
        ("2024F", "HB1001", "Senate-1253"),
    ],
)
def test_casts_add_up_to_the_printed_counts(session: str, bill: str, name: str) -> None:
    links = {f"{v.chamber}-{v.rcs}": v for v in parse_bill_page(page(session, bill))}
    roll = parse_roll_call(page(session, name))
    snap = vote_snap(links[name], roll, session_code(session), bill, {})
    assert counts_match(snap) is True
    assert len(snap.casts) == (100 if roll.chamber == "House" else 35)
    assert {c.position for c in snap.casts} <= {"aye", "nay", "not_voting", "present", "excused"}


def test_a_failed_passage_vote() -> None:
    [link] = parse_bill_page(page("2025", "HB1560"))
    roll = parse_roll_call(page("2025", "House-574"))
    snap = vote_snap(link, roll, "2025/2025R", "HB1560", {"achor": "p-1"})
    assert (snap.motion_kind, snap.result, snap.direction) == ("passage", "fail", 1)
    assert snap.reported_counts == {
        "aye": 35,
        "nay": 42,
        "not_voting": 8,
        "present": 15,
        "excused": 0,
    }
    assert snap.chamber_id == "ar-lower" and snap.record_kind == "roll_call"
    assert snap.source_key == "ar-arkleg:2025/2025R:House:574:HB1560"
    # The legislature's own date, Central (rule 7).
    assert snap.voted_on == date(2025, 3, 13) and snap.voted_at is not None
    assert snap.voted_at.utcoffset() is not None and snap.voted_at.hour == 15


def test_a_concurrence_and_the_thresholds() -> None:
    links = parse_bill_page(page("2025", "HB1220"))
    concur = vote_snap(links[2], parse_roll_call(page("2025", "House-201")), "c", "HB1220", {})
    assert (concur.motion_kind, concur.result) == ("concurrence", "pass")
    assert concur.threshold == "majority_elected"
    # HB 1001 is an appropriation: the page does not say which supermajority it needs.
    [first, _] = parse_bill_page(page("2025", "HB1001"))
    approp = vote_snap(first, parse_roll_call(page("2025", "House-29")), "c", "HB1001", {})
    assert approp.threshold == "other" and approp.result == "pass"


# --- the runner, against a scratch database ---------------------------------------------------


@pytest.fixture
def conn() -> Iterator[Any]:
    """A scratch copy of the migrated database, as kestrel_normalizer (rule 2)."""
    name = f"{DB}_t{uuid.uuid4().hex[:8]}"
    admin_sql(f'create database "{name}" template "{DB}"')
    c = pg8000.dbapi.connect(
        host=HOST, database=name, user="kestrel_normalizer", password="kestrel_normalizer"
    )
    try:
        yield c
    finally:
        c.close()
        scratch_dbs.release(name)


@pytest.fixture
def store(tmp_path: Path) -> LocalRawStore:
    return LocalRawStore(tmp_path / "raw")


class Site:
    """Answers GETs from the fixtures at their arkleg URLs; anything else is a 404."""

    def __init__(self) -> None:
        self.routes: dict[str, bytes] = {}
        self.calls: list[str] = []
        for session, bills in BILLS.items():
            code = session_code(session)
            for bill in bills:
                body = page(session, bill)
                self.routes[bill_url(bill, code)] = body
                for link in parse_bill_page(body):
                    self.routes[link.url] = page(session, f"{link.chamber}-{link.rcs}")

    def get(self, url: str) -> Response:
        self.calls.append(url)
        if url in self.routes:
            return Response(url, 200, "text/html", self.routes[url])
        return Response(url, 404, "text/html", b"not found")


def one(conn: Any, sql: str, *args: Any) -> Any:
    cur = conn.cursor()
    cur.execute(sql, args)
    row = cur.fetchone()
    conn.commit()
    return None if row is None else row[0]


def seed(conn: Any, last_action_on: date = date(2025, 3, 1)) -> None:
    ensure_state(conn, "ar")
    run_id = one(
        conn,
        "insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)"
        " values ('openstates', %s, 'backfill', 'succeeded', 't') returning id",
        AR,
    )
    for session, bills in BILLS.items():
        session_id = one(
            conn,
            "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
            " values (%s, %s, %s, 'regular', true) returning id",
            AR,
            session,
            f"{session} Session",
        )
        for bill in bills:
            number = int(bill[2:])
            one(
                conn,
                "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
                " base_number, identifier, title, stage, last_action_on, content_hash, changed_at,"
                " last_run_id) values (%s, %s, 'ar-lower', 'HB', %s, %s, 'An act', 'introduced',"
                " %s, %s, now(), %s) returning id",
                AR,
                session_id,
                number,
                f"HB {number}",
                last_action_on,
                f"{session}{bill}".encode(),
                run_id,
            )
    person = one(
        conn,
        "insert into core.people (full_name, family_name, sort_name, links)"
        " values ('Brandon Achor', 'Achor', 'Achor, Brandon', %s::jsonb) returning id",
        json.dumps(
            [
                {"url": "https://arkleg.state.ar.us/Legislators/Detail?member=Achor"},
                {"url": "https://www.arkansashouse.org/district/1"},
            ]
        ),
    )
    one(
        conn,
        "insert into core.person_roles (person_id, chamber_id, party, start_date)"
        " values (%s, 'ar-lower', 'Republican', '2023-01-09') returning id",
        person,
    )


def count(conn: Any, sql: str, *args: Any) -> int:
    return int(one(conn, sql, *args))


def test_the_first_run_backfills_every_session_silently(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    results = run_votes(conn, Site(), store, today=date(2026, 11, 20))
    assert [r.status for r in results] == ["succeeded", "succeeded", "succeeded"]
    assert (
        count(conn, "select count(*) from core.votes where source_key like 'ar-arkleg:%%'") == VOTES
    )
    assert count(conn, "select count(*) from core.votes where counts_match is not true") == 0
    assert count(conn, "select count(*) from core.bill_events") == 0  # rule 5
    # Every page is stored raw before it is parsed (rule 3): four bill pages and eight votes.
    assert count(conn, "select count(*) from ingest.raw_objects where source = 'ar-arkleg'") == 12
    # The member key links a cast to its person, with the party at the time of the vote.
    assert (
        count(
            conn,
            "select count(*) from core.vote_casts c join core.votes v on v.id = c.vote_id"
            " where v.chamber_id = 'ar-lower' and c.person_id is not null"
            " and c.party_at_vote = 'Republican'",
        )
        == 5
    )  # Achor is on all five House roll calls
    assert count(conn, "select count(*) from core.vote_tallies where casts_match is not true") == 0
    cursor = one(conn, "select cursor from ingest.cursors where adapter = %s", ADAPTER)
    cursor = cursor if isinstance(cursor, dict) else json.loads(cursor)
    assert sorted(cursor["done"]) == ["2024F", "2025"] and cursor["retry"] == {}
    assert all(datetime.fromisoformat(t) for t in cursor["done"].values())
    # The chambers' seat counts are set, so a majority of members elected has a number.
    assert one(conn, "select seats from core.chambers where id = 'ar-lower'") == 100
    assert one(conn, "select seats from core.chambers where id = 'ar-upper'") == 35


def test_a_second_run_writes_nothing_new(conn: Any, store: LocalRawStore) -> None:
    seed(conn, last_action_on=date(2026, 11, 18))
    run_votes(conn, Site(), store, today=date(2026, 11, 20))
    site = Site()
    [live] = run_votes(conn, site, store, today=date(2026, 11, 20))
    assert live.status == "succeeded" and live.counts["votes_written"] == 0
    assert live.counts["votes_already_stored"] == VOTES
    # A vote already stored is not fetched again; only the four bill pages are.
    assert len(site.calls) == 4
    assert count(conn, "select count(*) from core.bill_events") == 0


def test_a_live_run_records_each_new_roll_call(conn: Any, store: LocalRawStore) -> None:
    seed(conn, last_action_on=date(2026, 11, 18))
    save_cursor(conn, ADAPTER, AR, Cursor({"done": LIVE, "retry": {}}))
    conn.commit()
    [live] = run_votes(conn, Site(), store, today=date(2026, 11, 20))
    assert live.status == "succeeded" and live.counts["events"] == VOTES
    assert (
        count(
            conn,
            "select count(*) from core.bill_events e join core.event_keys k on k.id = e.event_id"
            " where k.type = 'vote.recorded'",
        )
        == VOTES
    )


def test_a_live_run_reads_only_recent_bills(conn: Any, store: LocalRawStore) -> None:
    seed(conn, last_action_on=date(2025, 3, 1))
    save_cursor(conn, ADAPTER, AR, Cursor({"done": LIVE, "retry": {}}))
    conn.commit()
    site = Site()
    [live] = run_votes(conn, site, store, today=date(2026, 11, 20))
    assert live.status == "succeeded" and site.calls == []


def test_a_failed_bill_page_is_retried_silently(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    site = Site()
    missing = bill_url("HB1560", "2025/2025R")
    site.routes.pop(missing)
    results = run_votes(conn, site, store, today=date(2026, 11, 20))
    assert [r.status for r in results] == ["succeeded", "partial", "succeeded"]
    cursor = one(conn, "select cursor from ingest.cursors where adapter = %s", ADAPTER)
    cursor = cursor if isinstance(cursor, dict) else json.loads(cursor)
    assert cursor["retry"]["2025/HB1560"]["attempts"] == 1

    # The page comes back: its roll call predates the backfill, so no alert fires.
    [live] = run_votes(conn, Site(), store, today=date(2026, 11, 20))
    assert live.status == "succeeded" and live.counts["votes_written"] == 1
    assert count(conn, "select count(*) from core.bill_events") == 0
    cursor = one(conn, "select cursor from ingest.cursors where adapter = %s", ADAPTER)
    cursor = cursor if isinstance(cursor, dict) else json.loads(cursor)
    assert cursor["retry"] == {}


def cursor_of(conn: Any) -> dict[str, Any]:
    value = one(conn, "select cursor from ingest.cursors where adapter = %s", ADAPTER)
    return value if isinstance(value, dict) else json.loads(value)


def test_a_failed_roll_call_does_not_hide_the_bills_others(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    site = Site()
    first = parse_bill_page(page("2025", "HB1220"))[0]
    site.routes.pop(first.url)  # House roll call 60, the bill's oldest
    run_votes(conn, site, store, today=date(2026, 11, 20))
    # The two later roll calls are stored; the bill waits to retry the one that failed.
    assert count(conn, "select count(*) from core.votes where source_key like '%%:HB1220'") == 2
    assert cursor_of(conn)["retry"]["2025/HB1220"]["attempts"] == 1
    # When it comes back, only that one is fetched: the stored two are not read again.
    site = Site()
    run_votes(conn, site, store, today=date(2026, 11, 20))
    assert count(conn, "select count(*) from core.votes where source_key like '%%:HB1220'") == 3
    assert [u for u in site.calls if "Votes?" in u] == [first.url]
    assert cursor_of(conn)["retry"] == {}
    assert count(conn, "select count(*) from core.bill_events") == 0


def test_history_is_silent_and_a_newer_vote_alerts(conn: Any, store: LocalRawStore) -> None:
    # HB 1220 failed in a backfill that started on Feb 1, 2025; its page now also lists two
    # roll calls taken after that. The one from before (Jan 30) is history: no alert. The
    # two after it are new: each records vote.recorded.
    seed(conn, last_action_on=date(2025, 3, 1))
    cutoff = datetime(2025, 2, 1, tzinfo=UTC).isoformat()
    retry = {
        "2025/HB1220": {"session": "2025", "bill_type": "HB", "base_number": 1220, "attempts": 5}
    }
    done = {"2024F": None, "2025": cutoff}
    save_cursor(conn, ADAPTER, AR, Cursor({"done": done, "retry": retry}))
    conn.commit()
    [live] = run_votes(conn, Site(), store, today=date(2026, 11, 20))
    assert live.status == "succeeded" and live.counts["votes_written"] == 3
    assert live.counts["events"] == 2
    cur = conn.cursor()
    cur.execute(
        "select k.dedupe_key from core.bill_events e join core.event_keys k on k.id = e.event_id"
    )
    keys = [r[0] for r in cur.fetchall()]
    conn.commit()
    assert len(keys) == 2 and not any(":House:60:" in k for k in keys)


def test_a_member_added_later_is_linked_to_stored_casts(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    cur = conn.cursor()
    # Neither his arkleg link nor his name is known yet, so neither the id link nor the name
    # fallback (K-172, decision 0267) can find him on the first pass.
    cur.execute(
        "update core.people set links = '[]'::jsonb, full_name = 'Unknown Member',"
        " family_name = 'Unknown', sort_name = 'Unknown, Member'"
    )
    conn.commit()
    run_votes(conn, Site(), store, today=date(2026, 11, 20))
    linked = "select count(*) from core.vote_casts where person_id is not null"
    assert count(conn, linked) == 0
    # The people import adds Achor's arkleg link; the next pass links his five casts without
    # fetching any roll call again, and with his party at the time of each vote.
    cur.execute(
        "update core.people set links = %s::jsonb, full_name = 'Brandon Achor',"
        " family_name = 'Achor', sort_name = 'Achor, Brandon'",
        (json.dumps([{"url": "https://arkleg.state.ar.us/Legislators/Detail?member=Achor"}]),),
    )
    conn.commit()
    site = Site()
    [live] = run_votes(conn, site, store, today=date(2026, 11, 20))
    assert live.counts["casts_relinked"] >= 5 and site.calls == []
    assert count(conn, linked + " and party_at_vote = 'Republican'") == 5
    assert count(conn, "select count(*) from core.bill_events") == 0


RAW = "select count(*) from ingest.raw_objects where source = 'ar-arkleg'"


def test_k290_an_unchanged_bill_page_is_not_stored_again(conn: Any, store: LocalRawStore) -> None:
    seed(conn, last_action_on=date(2026, 11, 18))
    run_votes(conn, Site(), store, today=date(2026, 11, 20))

    def measure(site: Site) -> tuple[int, int]:
        before = count(conn, RAW)
        [live] = run_votes(conn, site, store, today=date(2026, 11, 20))
        assert live.status == "succeeded" and live.counts["votes_written"] == 0
        return len(site.calls), count(conn, RAW) - before

    # The four recent bill pages, unchanged since the backfill stored them: none is stored.
    assert measure(Site()) == (4, 0)
    # A new form token alone is the same page.
    site = Site()
    url = next(u for u in site.routes if "Bills/Detail" in u)
    body = site.routes[url]
    assert b'name="__RequestVerificationToken" type="hidden" value="' in body
    site.routes[url] = body.replace(
        b'name="__RequestVerificationToken" type="hidden" value="',
        b'name="__RequestVerificationToken" type="hidden" value="new',
    )
    assert measure(site) == (4, 0)
    # A page that changed is stored before it is parsed (rule 3).
    site = Site()
    site.routes[url] = body + b"\n<!-- changed -->"
    assert measure(site) == (4, 1)
