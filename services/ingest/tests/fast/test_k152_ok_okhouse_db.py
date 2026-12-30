"""K-152 Oklahoma House floor votes against a scratch database (decision 0178).

The vote list and roll call files were recorded once from former.okhouse.gov
(tests/fixtures/ok_okhouse). The site keeps no history of its list, so the list as it stood
before the newest votes is the recorded page with those rows taken out. No test calls the site
(rule 14).

Checked here: a first run is a silent backfill; a before-and-after pair records exactly the new
roll calls; the same list again costs one request and writes nothing; a roll call the list has
scrolled past is fetched by its number; a roll call Open States stored first is taken over with no
second alert; a roll call whose bill is not in core yet is retried; casts add up and link to
members; and out of session the runner reads once a day.
"""

from __future__ import annotations

import gzip
import json
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.adapters.ok_okhouse import live
from kestrel_ingest.adapters.ok_okhouse.live import OK, run_live
from kestrel_ingest.adapters.ok_okhouse.parse import LIST_URL, SOURCE, roll_call_url
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

from fast.kit import (
    Recorded,
    ReplayHttp,
    assert_changes,
    assert_idempotent,
    assert_silent_backfill,
    count,
    run_events,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ok_okhouse"
MAY14 = datetime(2026, 5, 14, 21, 25, tzinfo=UTC)  # 4:25 PM Central, after roll call 1971
# Every measure on the recorded list. HB 1370 was filed in 2025 and carried over, so it is stored
# under the 2025 session, as Open States files it.
BILLS_2026 = [
    "SB 1589", "SB 2", "SB 893", "SB 1209", "SB 2143", "SB 833", "SB 740", "HB 3320", "SB 382",
    "SB 514", "HB 3021", "SJR 50", "HJR 1101", "SJR 53", "SJR 52", "SB 1884", "SB 1614", "SB 122",
]  # fmt: skip
BILLS_2025 = ["HB 1370"]
MEMBERS = [  # (given, family): the names the House prints as 'Caldwell (C)', 'Mr. Speaker'
    ("Chad", "Caldwell"),
    ("Trey", "Caldwell"),
    ("Kyle", "Hilbert"),
    ("Ronny", "Johns"),
    ("Denise", "Crosswhite Hader"),
]


def vote_list() -> bytes:
    return gzip.decompress((FIXTURES / "showvotes-20261127.html.gz").read_bytes())


def without(page: bytes, files: set[str]) -> bytes:
    """The list with the rows of these roll call files taken out."""

    def drop(m: re.Match[bytes]) -> bytes:
        found = re.search(rb"openRadWindow\('([A-Z0-9.]+)'\)", m[0])
        return b"" if found and found[1].decode() in files else m[0]

    return re.sub(rb'<tr class="rg(?:Alt)?Row".*?</tr>', drop, page, flags=re.S)


def files(first: int, last: int) -> set[str]:
    return {f"OKH{n:05d}.TXT" for n in range(first, last + 1)}


def site(page: bytes) -> ReplayHttp:
    routes = {LIST_URL: Recorded(page, "text/html")}
    for path in (FIXTURES / "60LEG").glob("OKH*.TXT.gz"):
        name = path.name.removesuffix(".gz")
        routes[roll_call_url(60, name)] = Recorded(gzip.decompress(path.read_bytes()), "text/plain")
    return ReplayHttp(routes)


def one(conn: Any, sql: str, *args: Any) -> Any:
    cur = conn.cursor()
    cur.execute(sql, args)
    row = cur.fetchone()
    conn.commit()
    return None if row is None else row[0]


def seed(conn: Any, *, skip: tuple[str, ...] = ()) -> None:
    """Oklahoma as the Open States loader leaves it: the 2025 and 2026 sessions with their
    dates, the bills, and a few representatives."""
    ensure_state(conn, "ok")
    run_id = one(
        conn,
        "insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)"
        " values ('openstates', %s, 'backfill', 'succeeded', 't') returning id",
        OK,
    )
    for year, bills in (("2025", BILLS_2025), ("2026", BILLS_2026)):
        session_id = one(
            conn,
            "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
            " start_date, end_date) values (%s, %s, %s, 'regular', true, %s, %s) returning id",
            OK,
            year,
            f"{year} Regular Session",
            date(int(year), 2, 1),
            date(int(year), 5, 30),
        )
        for bill in bills:
            if bill in skip:
                continue
            bill_type, number = bill.split()
            one(
                conn,
                "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id,"
                " bill_type, base_number, identifier, title, stage, last_action_on,"
                " content_hash, changed_at, last_run_id) values (%s, %s, %s, %s, %s, %s,"
                " 'An act', 'introduced', '2026-05-01', %s, now(), %s) returning id",
                OK,
                session_id,
                "ok-lower" if bill_type.startswith("H") else "ok-upper",
                bill_type,
                int(number),
                bill,
                f"{year}{bill}".encode(),
                run_id,
            )
    for given, family in MEMBERS:
        person = one(
            conn,
            "insert into core.people (full_name, given_name, family_name, sort_name)"
            " values (%s, %s, %s, %s) returning id",
            f"{given} {family}",
            given,
            family,
            f"{family}, {given}",
        )
        one(
            conn,
            "insert into core.person_roles (person_id, chamber_id, party, start_date)"
            " values (%s, 'ok-lower', 'Republican', '2024-11-20') returning id",
            person,
        )


def stored(conn: Any) -> int:
    return count(conn, "select count(*) from core.votes where source_key like 'ok-okhouse:%%'")


def cursor_of(conn: Any) -> dict[str, Any]:
    return dict(load_cursor(conn, SOURCE, OK).value)


def backfill(
    conn: Any, store: LocalRawStore, page: bytes, now: datetime = MAY14 - timedelta(days=1)
) -> None:
    result = run_live(conn, site(page), store, now=now)
    assert_silent_backfill(conn, result)


# --- the tests -----------------------------------------------------------------------------------


def test_first_run_is_a_silent_backfill(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    http = site(vote_list())
    result = run_live(conn, http, store, now=MAY14)
    assert_silent_backfill(conn, result)
    assert result is not None and result.counts["changed"] == 20
    assert stored(conn) == 20
    assert count(conn, "select count(*) from core.bill_events") == 0  # rule 5
    # The list and every roll call are stored raw before they are parsed (rule 3).
    assert count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE) == 21
    assert http.urls[0] == LIST_URL and len(http.urls) == 21
    value = cursor_of(conn)
    assert (value["legislature"], value["high"], value["pending"]) == (60, 1971, {})


def test_a_before_and_after_pair_writes_exactly_the_expected_events(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    backfill(conn, store, without(vote_list(), files(1970, 1971)))
    assert stored(conn) == 18
    http = site(vote_list())
    result = run_live(conn, http, store, now=MAY14)
    assert_changes(conn, result, [("SB 1589", "vote.recorded"), ("SB 2", "vote.recorded")])
    assert http.urls == [
        LIST_URL,
        roll_call_url(60, "OKH01970.TXT"),
        roll_call_url(60, "OKH01971.TXT"),
    ]
    # The alert carries the action and its result, the House's passage or failure.
    cur = conn.cursor()
    cur.execute(
        "select e.payload from core.bill_events e join core.bills b on b.id = e.bill_id"
        " where b.identifier = 'SB 2' and e.run_id = %s",
        (result.run_id,),  # type: ignore[union-attr]
    )
    payload = cur.fetchone()[0]
    conn.commit()
    payload = payload if isinstance(payload, dict) else json.loads(payload)
    assert payload["motion"] == "FOURTH READING FAILED"
    assert payload["counts"] == {"aye": 20, "nay": 67, "excused": 12, "not_voting": 0}
    assert payload["counts_match"] is True


def test_the_same_list_twice_writes_nothing(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    backfill(conn, store, vote_list())
    raws = count(conn, "select count(*) from ingest.raw_objects")
    http = site(vote_list())
    result = run_live(conn, http, store, now=MAY14)
    assert_idempotent(conn, result)
    assert result is not None and result.counts["list_unchanged"] == 1
    assert http.urls == [LIST_URL]  # one request, and the same bytes are not stored again
    assert count(conn, "select count(*) from ingest.raw_objects") == raws


def test_the_same_payload_twice_writes_no_new_events(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rewind the cursor and skip the stored-vote check, so the run fetches every listed roll
    call again and hands the same payloads to the committer: nothing new is written."""
    seed(conn)
    backfill(conn, store, vote_list())
    monkeypatch.setattr(live, "_stored", lambda conn, key: False)
    value = cursor_of(conn)
    save_cursor(conn, SOURCE, OK, Cursor({**value, "high": 1951, "list_sha": ""}))
    conn.commit()
    result = run_live(conn, site(vote_list()), store, now=MAY14)
    assert_idempotent(conn, result)
    assert result is not None and result.counts["roll_calls_fetched"] == 20
    assert result.counts["changed"] == 0
    assert stored(conn) == 20


def test_a_roll_call_the_list_scrolled_past_is_fetched_by_number(
    conn: Any, store: LocalRawStore
) -> None:
    """The runner was off while more votes went by than the list shows: the list now shows only
    roll calls 1967 to 1971, and the runner last saw 1960."""
    seed(conn)
    # The backfill ran at 12:05 PM Central on May 7, between roll calls 1960 and 1961.
    may7 = datetime(2026, 5, 7, 17, 5, tzinfo=UTC)
    backfill(conn, store, without(vote_list(), files(1961, 1971)), now=may7)
    page = without(vote_list(), files(1952, 1966))
    http = site(page)
    result = run_live(conn, http, store, now=MAY14)
    assert result is not None and result.status == "succeeded", result and result.errors
    assert http.urls[1:] == [roll_call_url(60, f"OKH{n:05d}.TXT") for n in range(1961, 1972)]
    assert len(run_events(conn, result.run_id)) == 11
    assert cursor_of(conn)["high"] == 1971


def test_open_states_copy_is_taken_over_without_a_second_alert(
    conn: Any, store: LocalRawStore
) -> None:
    seed(conn)
    backfill(conn, store, without(vote_list(), files(1970, 1971)))
    bill = one(conn, "select id from core.bills where identifier = 'SB 2'")
    os_run = one(
        conn,
        "insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)"
        " values ('openstates', %s, 'live', 'succeeded', 't') returning id",
        OK,
    )
    session = one(conn, "select session_id from core.bills where id = %s", bill)
    old = one(
        conn,
        "insert into core.votes (bill_id, session_id, chamber_id, source_key, voted_on, motion,"
        " motion_kind, threshold, record_kind, result, reported_counts, last_run_id)"
        " values (%s, %s, 'ok-lower', 'openstates:ok-vote-1', '2026-05-14', 'Fourth Reading',"
        " 'passage', 'majority_elected', 'roll_call', 'fail', %s::jsonb, %s) returning id",
        bill,
        session,
        json.dumps({"yes": 20, "no": 67}),
        os_run,
    )
    result = run_live(conn, site(vote_list()), store, now=MAY14)
    assert_changes(conn, result, [("SB 1589", "vote.recorded")])
    assert one(conn, "select removed_at is not null from core.votes where id = %s", old) is True
    replaced_by = one(conn, "select replaced_by::text from core.votes where id = %s", old)
    assert replaced_by == one(
        conn, "select id::text from core.votes where source_key = 'ok-okhouse:60:1970'"
    )


def test_a_roll_call_whose_bill_is_not_in_core_is_retried(conn: Any, store: LocalRawStore) -> None:
    seed(conn, skip=("SB 1589",))
    backfill(conn, store, without(vote_list(), files(1970, 1971)))
    first = run_live(conn, site(vote_list()), store, now=MAY14)
    assert first is not None and first.status == "partial"
    assert [e["ref"] for e in first.errors] == ["OKH01971.TXT"]
    assert run_events(conn, first.run_id) == [("SB 2", "vote.recorded")]
    assert cursor_of(conn)["pending"] == {"1971": 1}
    # Open States brings the bill; the next run reads the roll call first and alerts on it.
    session = one(conn, "select id from core.sessions where identifier = '2026'")
    run_id = one(conn, "select id from ingest.runs where adapter = 'openstates' limit 1")
    one(
        conn,
        "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
        " base_number, identifier, title, stage, last_action_on, content_hash, changed_at,"
        " last_run_id) values (%s, %s, 'ok-upper', 'SB', 1589, 'SB 1589', 'An act',"
        " 'introduced', '2026-05-01', 'x', now(), %s) returning id",
        OK,
        session,
        run_id,
    )
    again = run_live(conn, site(vote_list()), store, now=MAY14 + timedelta(minutes=5))
    assert_changes(conn, again, [("SB 1589", "vote.recorded")])
    assert cursor_of(conn)["pending"] == {}


def test_a_retried_roll_call_from_before_the_backfill_stays_silent(
    conn: Any, store: LocalRawStore
) -> None:
    """A roll call the backfill could not write is history wherever it is first stored."""
    seed(conn, skip=("SB 122",))
    result = run_live(conn, site(vote_list()), store, now=MAY14)
    assert result is not None and result.status == "partial"
    assert cursor_of(conn)["pending"] == {"1952": 1}
    session = one(conn, "select id from core.sessions where identifier = '2026'")
    run_id = one(conn, "select id from ingest.runs where adapter = 'openstates' limit 1")
    one(
        conn,
        "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
        " base_number, identifier, title, stage, last_action_on, content_hash, changed_at,"
        " last_run_id) values (%s, %s, 'ok-upper', 'SB', 122, 'SB 122', 'An act',"
        " 'introduced', '2026-05-01', 'x', now(), %s) returning id",
        OK,
        session,
        run_id,
    )
    again = run_live(conn, site(vote_list()), store, now=MAY14 + timedelta(minutes=5))
    assert again is not None and again.status == "succeeded" and again.counts["changed"] == 1
    assert run_events(conn, again.run_id) == []


def test_casts_add_up_and_link_to_members(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    backfill(conn, store, vote_list())
    assert count(conn, "select count(*) from core.vote_tallies where casts_match is not true") == 0
    # Each roll call names the five seeded members once: both Caldwells by their initials, the
    # Speaker as "Mr. Speaker", and Crosswhite Hader by her two-word surname.
    linked = count(
        conn,
        "select count(*) from core.vote_casts c join core.votes v on v.id = c.vote_id"
        " where v.source_key = 'ok-okhouse:60:1971' and c.person_id is not null",
    )
    assert linked == 5
    speaker = one(
        conn,
        "select p.family_name from core.vote_casts c join core.votes v on v.id = c.vote_id"
        " join core.people p on p.id = c.person_id"
        " where v.source_key = 'ok-okhouse:60:1971' and c.name_raw = 'Mr. Speaker'",
    )
    assert speaker == "Hilbert"
    trey = one(
        conn,
        "select p.given_name from core.vote_casts c join core.votes v on v.id = c.vote_id"
        " join core.people p on p.id = c.person_id"
        " where v.source_key = 'ok-okhouse:60:1971' and c.name_raw = 'Caldwell (T)'",
    )
    assert trey == "Trey"
    # The carried-over HB 1370 is found under 2025.
    assert (
        one(
            conn,
            "select s.identifier from core.votes v join core.sessions s on s.id = v.session_id"
            " where v.source_key = 'ok-okhouse:60:1968'",
        )
        == "2025"
    )
    assert one(conn, "select seats from core.chambers where id = 'ok-lower'") == 101


def test_a_member_added_later_is_linked_to_stored_casts(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    backfill(conn, store, vote_list())
    person = one(
        conn,
        "insert into core.people (full_name, given_name, family_name, sort_name)"
        " values ('Rob Hall', 'Rob', 'Hall', 'Hall, Rob') returning id",
    )
    one(
        conn,
        "insert into core.person_roles (person_id, chamber_id, party, start_date)"
        " values (%s, 'ok-lower', 'Republican', '2024-11-20') returning id",
        person,
    )
    result = run_live(conn, site(vote_list()), store, now=MAY14)
    assert_idempotent(conn, result)
    # Hall is on all 20 roll calls: 20 casts linked. The K-225 trigger gives each his party as
    # it links it (decision 0306), so no second fill counts them again.
    assert result is not None and result.counts["casts_relinked"] == 20
    assert count(conn, "select count(*) from core.vote_casts where person_id = %s", person) == 20
    assert (
        count(
            conn,
            "select count(*) from core.vote_casts where person_id = %s"
            " and party_at_vote = 'Republican'",
            person,
        )
        == 20
    )


def test_out_of_session_the_runner_reads_at_its_idle_pace(conn: Any, store: LocalRawStore) -> None:
    seed(conn)
    later = datetime(2026, 11, 27, 15, 0, tzinfo=UTC)
    assert run_live(conn, site(vote_list()), store, now=later) is not None
    assert run_live(conn, site(vote_list()), store, now=later + timedelta(minutes=2)) is None
    assert run_live(conn, site(vote_list()), store, now=later + timedelta(days=1)) is not None
