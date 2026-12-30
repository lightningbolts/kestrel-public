"""K-357: Utah committee roll calls take their casts from the committee minutes (decision 0428).

The bill JSON gives a committee roll call its counts only ("4-0-3"). The minutes of the meeting,
linked from the bill's agenda list (`minutesURL`), print each motion with its tally and the
members in each column. The payloads are the K-132 recordings and the minutes recorded for
K-357 (tests/fixtures/ut_legislature, its `minutes/` folder); no test calls the site (rule 14).
"""

from __future__ import annotations

import gzip
import json
import uuid
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pytest
from fast.kit import ReplayHttp, count, run_events, run_kind
from fast.test_k132_ut_legislature_db import T0, routes
from kestrel_ingest.adapters.ut_legislature import live
from kestrel_ingest.adapters.ut_legislature.parse import (
    SOURCE,
    UT,
    bill_refs,
    parse_bill,
    parse_minutes,
    wanted_minutes,
)
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor
from wa_wslws import conftest as wa_db

from scripts.testing import scratch_db as scratch_dbs

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "ut_legislature"
TODAY = date(2026, 12, 1)
LATER = datetime(2026, 12, 1, 18, 0, tzinfo=UTC)


def read(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.gz").read_bytes())


def minutes_for(body: bytes) -> dict[str, bytes]:
    return {p: read(f"minutes/minutes-{p.rsplit('/', 1)[1]}") for p in wanted_minutes(body)}


def committee_votes(number: str, minutes: dict[str, bytes] | None = None) -> list[Any]:
    body = read(f"{number}.json")
    snap = parse_bill(body, today=TODAY, minutes=minutes_for(body) if minutes is None else minutes)
    return [v for v in snap.votes if v.motion_kind == "committee"]


# --- parsing --------------------------------------------------------------------------------------


def test_a_recorded_committee_vote_parses_into_casts_that_add_up() -> None:
    # S.B. 296 in the Senate Economic Development and Workforce Services Committee, 2026-02-23:
    # "Senate Comm - Favorable Recommendation", 4-1-1.
    vote = committee_votes("SB0296")[0]
    assert vote.voted_on == date(2026, 2, 23) and vote.reported_counts == {
        "aye": 4,
        "nay": 1,
        "absent": 1,
    }
    tally = Counter(c.position for c in vote.casts)
    assert tally == {"aye": 4, "nay": 1, "absent": 1}
    assert not vote.count_failed
    # Names as the minutes print them, without the title: linked like any "C. Wilson" cast.
    assert all(not c.name_raw.startswith(("Sen.", "Rep.")) for c in vote.casts)
    assert all(". " in c.name_raw for c in vote.casts)


def test_every_recorded_committee_roll_call_adds_up_to_its_tally() -> None:
    seen = 0
    for number in ("HCR001", "HJR001", "HR0001", "SB0037", "SB0296"):
        for vote in committee_votes(number):
            tally = Counter(c.position for c in vote.casts)
            assert dict(tally) == {k: n for k, n in vote.reported_counts.items() if n}, number
            seen += 1
    assert seen == 10


def test_substitute_and_report_votes_take_their_own_motions() -> None:
    # H.J.R. 1 in House Rules, 2026-01-20: two roll calls of 8-0-0, the substitute and then the
    # favorable report. Each takes the motion of its own kind, in order.
    minutes = parse_minutes(read("minutes/minutes-00000480.htm"))
    on_hjr1 = [m for m in minutes if "HJR001" in m.bills]
    assert [m.kind for m in on_hjr1] == ["substitute", "report"]
    assert "replace HJR001 with HJR001S01" in on_hjr1[0].text
    sub, report = committee_votes("HJR001")[:2]
    assert sub.motion == "House Comm - Substitute Recommendation" and len(sub.casts) == 8
    assert report.motion == "House Comm - Favorable Recommendation" and len(report.casts) == 8


def test_a_motion_is_found_by_its_code_or_its_agenda_item() -> None:
    assert bill_refs("Sen. Brammer moved to pass HB0047S01 out favorably.") == ("HB0047",)
    assert bill_refs("5.1st Sub. H.B. 47 Vehicle Registration") == ("HB0047",)
    assert bill_refs("3.S.C.R. 7 Concurrent Resolution") == ("SCR007",)
    assert bill_refs("2.H.J.R. 1 Joint Rules Resolution") == ("HJR001",)
    # A motion that names no bill belongs to its agenda item; the approval of minutes, to none.
    minutes = parse_minutes(read("minutes/minutes-00000480.htm"))
    assert minutes[0].bills == () and minutes[0].counts == (5, 0, 3)


def test_without_minutes_a_committee_vote_keeps_its_counts_only() -> None:
    for vote in committee_votes("SB0296", minutes={}):
        assert vote.casts == () and not vote.count_failed


def test_names_that_do_not_add_up_fail_the_count_check() -> None:
    body = read("SB0296.json")
    minutes = minutes_for(body)
    path = next(p for p in minutes if p.endswith("00001808.htm"))
    # One aye name lost from the page: the tally still says 4-1-1.
    page = minutes[path].decode()
    minutes[path] = page.replace("Sen. A. Millner<br>", "").encode()
    vote = [
        v
        for v in parse_bill(body, today=TODAY, minutes=minutes).votes
        if v.motion_kind == "committee"
    ][0]
    assert vote.casts == () and vote.count_failed


def test_floor_votes_stay_without_casts() -> None:
    body = read("SB0296.json")
    snap = parse_bill(body, today=TODAY, minutes=minutes_for(body))
    floor = [v for v in snap.votes if v.motion_kind != "committee"]
    assert floor and all(v.casts == () for v in floor)  # svotes.jsp stays disallowed


# --- the reload (database) ---------------------------------------------------------------------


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


def without_minutes(at: datetime) -> dict[str, Any]:
    return {u: r for u, r in routes(at).items() if "/interim/" not in u}


def castless(conn: Any) -> int:
    return count(
        conn,
        "select count(*) from core.votes v where v.motion_kind = 'committee'"
        " and v.removed_at is null and v.source_key like '2026GS/committee/%%'"
        " and not exists (select 1 from core.vote_casts c where c.vote_id = v.id)",
    )


def seed_as_production(conn: Any, store: Any) -> None:
    """The adapter's backfill before K-357: committee roll calls with counts and no casts."""
    from fast.test_k132_ut_legislature_db import run

    http = ReplayHttp(without_minutes(T0))
    run(conn, store, T0, http)
    assert castless(conn) > 0
    state = load_cursor(conn, SOURCE, UT).value
    assert "backfill" not in state


def test_fill_casts_is_a_silent_backfill_that_fills_the_committee_votes(
    conn: Any, store: Any
) -> None:
    seed_as_production(conn, store)
    before = castless(conn)
    votes = count(conn, "select count(*) from core.votes")
    todo = live.fill_todo(conn, live.State.load(load_cursor(conn, SOURCE, UT).value))
    assert sorted(todo) == ["HCR001", "HJR001", "HR0001", "SB0037", "SB0296"]

    http = ReplayHttp(routes(T0))
    result = live.fill_casts(conn, http, store, now=LATER)
    assert result.status == "succeeded", result.errors
    assert run_kind(conn, result.run_id) == "backfill"
    assert run_events(conn, result.run_id) == []  # no events, so no delivery (rule 5)
    # Every delivery comes from one event, so none can be sent for the fill.
    assert count(conn, "select count(*) from core.bill_events") == 0
    assert castless(conn) < before
    assert count(conn, "select count(*) from core.votes") == votes  # no second row
    # Every committee roll call of the read bills now adds up to its counts.
    cur = conn.cursor()
    cur.execute(
        "select v.reported_counts, (select jsonb_object_agg(p.position, p.n) from"
        " (select position, count(*) n from core.vote_casts c where c.vote_id = v.id"
        " group by position) p) from core.votes v where v.motion_kind = 'committee'"
        " and v.removed_at is null"
    )
    rows = cur.fetchall()
    conn.commit()
    for counts, casts in rows:
        counts = json.loads(counts) if isinstance(counts, str) else counts
        casts = json.loads(casts) if isinstance(casts, str) else casts
        assert casts == {k: n for k, n in counts.items() if n}
    # The bills were read in full and their minutes stored raw before parsing (rule 3).
    assert sum(u.endswith(".json") for u in http.urls) == len(todo)
    assert (
        count(conn, "select count(*) from ingest.raw_objects where url like %s", "%/interim/%") == 7
    )


def test_a_second_fill_fetches_nothing(conn: Any, store: Any) -> None:
    seed_as_production(conn, store)
    live.fill_casts(conn, ReplayHttp(routes(T0)), store, now=LATER)
    http = ReplayHttp(routes(T0))
    result = live.fill_casts(conn, http, store, now=LATER)
    assert result.status == "succeeded" and http.urls == []
    assert run_events(conn, result.run_id) == []


def test_minutes_already_stored_are_read_back_not_fetched(conn: Any, store: Any) -> None:
    from fast.test_k132_ut_legislature_db import run

    run(conn, store, T0, ReplayHttp(routes(T0)))
    assert castless(conn) == 0
    state = live.State.load(load_cursor(conn, SOURCE, UT).value)
    assert len(state.minutes) == 7  # each meeting's minutes, by path, with its SHA-256
    # Drop the committee casts, as if they had never been read: the fill reads each bill again
    # and finds every meeting's minutes in the raw store.
    cur = conn.cursor()
    cur.execute(
        "delete from core.vote_casts c using core.votes v where v.id = c.vote_id"
        " and v.motion_kind = 'committee'"
    )
    conn.commit()
    http = ReplayHttp(routes(T0))
    result = live.fill_casts(conn, http, store, now=LATER)
    assert result.status == "succeeded", result.errors
    assert http.urls and all(u.endswith(".json") for u in http.urls)
    assert result.counts["minutes_reused"] >= 7 and result.counts["minutes_fetched"] == 0
    assert castless(conn) == 0
