"""K-372: `--fill-casts --session` fills the committee casts of a session the cursor has left
(decision 0442).

The Utah cursor moves to the next general session in December (`general_session`), so the
K-357 fill, scoped to the cursor's session, found nothing of 2026 once the cursor named 2027GS.
These tests seed the K-132 recordings as production had them (2026 committee roll calls with
counts and no casts), move the cursor to 2027GS as a new session's first live run does, and
fill 2026GS. No test calls the site (rule 14).
"""

from __future__ import annotations

import copy
import uuid
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from fast.kit import ReplayHttp, count, run_events, run_kind
from fast.test_k132_ut_legislature_db import T0, routes
from kestrel_ingest.adapters.ut_legislature import live
from kestrel_ingest.adapters.ut_legislature.parse import SOURCE, UT
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor
from test_k357_ut_committee_casts import castless, seed_as_production
from wa_wslws import conftest as wa_db

from scripts.testing import scratch_db as scratch_dbs

LATER = datetime(2026, 12, 1, 18, 0, tzinfo=UTC)
BILLS = ["HCR001", "HJR001", "HR0001", "SB0037", "SB0296"]


# --- the cursor ------------------------------------------------------------------------------


def test_an_old_flat_filled_list_belongs_to_the_cursors_session() -> None:
    state = live.State.load({"session": "2026GS", "filled": ["SB0296", "HB0001"]})
    assert state.filled == {"2026GS": ["SB0296", "HB0001"]}
    assert live.State.load({"session": "2027GS", "filled": []}).filled == {}
    # Written back keyed by session, and read back the same.
    value = state.cursor().value
    assert value["filled"] == {"2026GS": ["SB0296", "HB0001"]}
    assert live.State.load(value).filled == state.filled


def test_the_fill_command_takes_a_session() -> None:
    assert live.fill_args([]) == (None, False)
    assert live.fill_args(["--dry-run"]) == (None, True)
    assert live.fill_args(["--session", "2026GS"]) == ("2026GS", False)
    assert live.fill_args(["--session", "2026GS", "--dry-run"]) == ("2026GS", True)
    assert live.fill_args(["--dry-run", "--session", "2025S1"]) == ("2025S1", True)
    for bad in (["--session"], ["--session", "2026"], ["--sesion", "2026GS"], ["x"]):
        with pytest.raises(ValueError):
            live.fill_args(bad)


# --- the fill (database) ---------------------------------------------------------------------


@pytest.fixture
def scratch() -> Iterator[str]:
    name = f"{wa_db.DB}_t{uuid.uuid4().hex[:8]}"
    wa_db.admin_sql(f'create database "{name}" template "{wa_db.DB}"')
    try:
        yield name
    finally:
        scratch_dbs.release(name)


@pytest.fixture
def conn(scratch: str) -> Iterator[Any]:
    c = wa_db.connect(scratch)
    try:
        yield c
    finally:
        c.close()


@pytest.fixture
def store(tmp_path: Any) -> LocalRawStore:
    return LocalRawStore(tmp_path / "raw")


def move_to_2027(conn: Any) -> dict[str, Any]:
    """The cursor as a first 2027GS live run leaves it: the session's own validators, bills
    and listing, and the 2026 minutes it no longer keeps. Returns the cursor's value."""
    old = live.State.load(load_cursor(conn, SOURCE, UT).value)
    state = live.State(session="2027GS", retry={}, checked_at=old.checked_at)
    url = "https://le.utah.gov/data/2027GS/HB0001.json"
    state.validators = {url: {"etag": '"abc"'}}
    state.bills = {"HB0001": {"last": "2026-12-01 09:00:00", "seen": LATER.isoformat()}}
    state.listing = {"HB0001": "2026-12-01 09:00:00"}
    state.listing_at = LATER.isoformat()
    save_cursor(conn, SOURCE, UT, state.cursor())
    return copy.deepcopy(load_cursor(conn, SOURCE, UT).value)


def test_fill_todo_lists_the_past_sessions_bills_only_when_asked(conn: Any, store: Any) -> None:
    seed_as_production(conn, store)
    move_to_2027(conn)
    state = live.State.load(load_cursor(conn, SOURCE, UT).value)
    assert state.session == "2027GS"
    assert live.fill_todo(conn, state) == []  # the default: the cursor's session
    assert live.fill_todo(conn, state, "2026GS") == BILLS


def test_a_past_session_fill_names_the_members_and_leaves_the_cursor(conn: Any, store: Any) -> None:
    seed_as_production(conn, store)
    before = move_to_2027(conn)
    assert castless(conn) > 0
    votes = count(conn, "select count(*) from core.votes")

    http = ReplayHttp(routes(T0))
    result = live.fill_casts(conn, http, store, now=LATER, session="2026GS")
    assert result.status == "succeeded", result.errors
    assert run_kind(conn, result.run_id) == "backfill"
    assert run_events(conn, result.run_id) == []  # no events, so no delivery (rule 5)
    assert count(conn, "select count(*) from core.bill_events") == 0
    assert count(conn, "select count(*) from core.votes") == votes  # no second row
    assert castless(conn) == 0
    # Only the 2026GS bills and their minutes were read.
    bills = [u for u in http.urls if u.endswith(".json")]
    assert sorted(bills) == [f"https://le.utah.gov/data/2026GS/{n}.json" for n in BILLS]

    # S.B. 296 in Senate Economic Development and Workforce Services, 2026-02-23, 4-1-1: its
    # members are named.
    cur = conn.cursor()
    cur.execute(
        "select c.position, c.name_raw from core.vote_casts c join core.votes v"
        " on v.id = c.vote_id join core.bills b on b.id = v.bill_id"
        " where b.jurisdiction_id = %s and b.bill_type = 'SB' and b.base_number = 296"
        " and v.motion_kind = 'committee' and v.voted_on = '2026-02-23'",
        (UT,),
    )
    casts = cur.fetchall()
    conn.commit()
    assert Counter(p for p, _ in casts) == {"aye": 4, "nay": 1, "absent": 1}
    assert all(name and ". " in name for _, name in casts)

    # The live cursor is as it was: its session, validators, bills, listing and minutes. Only
    # the fill's progress of 2026GS is new.
    after = load_cursor(conn, SOURCE, UT).value
    assert after["session"] == "2027GS"
    for key in ("validators", "bills", "listing", "listing_at", "queue", "retry", "silent"):
        assert after[key] == before[key], key
    assert "backfill" not in after
    assert after["filled"] == {"2026GS": BILLS}

    # A second fill of 2026GS reads nothing, and the default fill still has nothing to do.
    http = ReplayHttp(routes(T0))
    again = live.fill_casts(conn, http, store, now=LATER, session="2026GS")
    assert again.status == "succeeded" and http.urls == []
    assert run_events(conn, again.run_id) == []
    state = live.State.load(load_cursor(conn, SOURCE, UT).value)
    assert live.fill_todo(conn, state, "2026GS") == []
    assert live.fill_todo(conn, state) == []


def test_a_stopped_fill_resumes_where_it_stopped(conn: Any, store: Any) -> None:
    seed_as_production(conn, store)
    move_to_2027(conn)
    # A fill that stopped after its first bills: they are in the 2026GS progress.
    state = live.State.load(load_cursor(conn, SOURCE, UT).value)
    state.filled = {"2026GS": BILLS[:2]}
    save_cursor(conn, SOURCE, UT, state.cursor())
    http = ReplayHttp(routes(T0))
    result = live.fill_casts(conn, http, store, now=LATER, session="2026GS")
    assert result.status == "succeeded", result.errors
    bills = sorted(u.rsplit("/", 1)[1] for u in http.urls if u.endswith(".json"))
    assert bills == [f"{n}.json" for n in BILLS[2:]]
    assert load_cursor(conn, SOURCE, UT).value["filled"] == {"2026GS": BILLS}


def test_a_new_session_keeps_the_fill_progress_of_the_old_one(conn: Any, store: Any) -> None:
    """The first 2027GS live run starts a new cursor; the 2026GS fill progress stays in it, so
    a fill of 2026GS made before the session moved is not read again."""
    seed_as_production(conn, store)
    live.fill_casts(conn, ReplayHttp(routes(T0)), store, now=LATER)
    assert load_cursor(conn, SOURCE, UT).value["filled"] == {"2026GS": BILLS}
    # December 2026: the cursor moves to 2027GS. Out of session with no listing recorded, the
    # run reads the 2027GS listing and fails it; the cursor still moves.
    http = ReplayHttp({})
    live.run_live(conn, http, store, now=datetime(2026, 12, 2, 18, 0, tzinfo=UTC))
    after = load_cursor(conn, SOURCE, UT).value
    assert after["session"] == "2027GS"
    assert after["filled"] == {"2026GS": BILLS}
