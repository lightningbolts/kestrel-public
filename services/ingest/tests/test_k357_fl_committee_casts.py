"""K-357: Florida House committee roll calls take their casts from `billvote.aspx` (decision 0428).

The House bill page links each House committee roll call ('See Votes'). Its page names every
member's vote and prints the totals. The payloads are the K-128 recordings and the committee
vote pages recorded for K-357 (tests/fixtures/fl_flhouse); no test calls the site (rule 14).

The database is seeded as production stood: Open States holds CS/HB 967 of 2026 with its two
House committee roll calls as counts only, and the Florida adapter holds the 2026D special
session (its first backfill).
"""

from __future__ import annotations

import json
import uuid
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, date, datetime
from typing import Any

import pytest
from fast.kit import Recorded, ReplayHttp, count, run_events, run_kind
from fast.test_k128_fl_flhouse_db import MANIFEST, SITE_MAP, SPECIAL_D, body, recorded, routes
from kestrel_ingest.adapters.fl_flhouse import live
from kestrel_ingest.adapters.fl_flhouse.parse import (
    FL,
    SOURCE,
    TZ,
    bill_url,
    read_bill_page,
    read_committee_vote,
    read_floor_vote,
    snapshot,
)
from kestrel_ingest.pipeline.commit import commit_snapshot
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor
from wa_wslws import conftest as wa_db

from scripts.testing import scratch_db as scratch_dbs

HB967 = 83593  # CS/HB 967 (2026): two House committee roll calls
HB1D = 84427  # HB 1D (2026D): one, 8-3
APR30 = datetime(2026, 5, 1, 3, 0, tzinfo=UTC)
LATER = datetime(2026, 12, 1, 18, 0, tzinfo=UTC)


def page(bill_id: int) -> Any:
    p = read_bill_page(body(f"bill-{bill_id}.html"), bill_id)
    assert p is not None
    return p


def committee(vote_id: int) -> Any:
    return read_committee_vote(body(f"committee-vote-{vote_id}.html"))


def committee_snap(bill_id: int) -> Any:
    p = page(bill_id)
    votes = {row.vote_id: committee(row.vote_id) for row in p.committee_votes}
    return snapshot(p, {}, committee_votes=votes)


# --- parsing --------------------------------------------------------------------------------------


def test_the_bill_page_links_its_house_committee_roll_calls() -> None:
    assert [r.vote_id for r in page(HB967).committee_votes] == [75262, 75508]
    assert [r.vote_id for r in page(HB1D).committee_votes] == [77151]
    assert page(HB967).committee_votes[0].url == (
        "https://www.flhouse.gov/Sections/Committees/billvote.aspx?VoteId=75262&IsPCB=0"
        "&BillId=83593&"
    )


def test_a_recorded_committee_vote_parses_into_casts_that_add_up() -> None:
    # HB 1D in the Select Committee on Congressional Redistricting, April 28, 2026: 8 to 3.
    vote = [v for v in committee_snap(HB1D).votes if v.motion_kind == "committee"][0]
    assert vote.source_key == "2026D/HB 1/committee-vote/77151"
    assert vote.chamber_id == "fl-lower" and vote.voted_on == date(2026, 4, 28)
    assert vote.motion == "Favorable (Select Committee on Congressional Redistricting)"
    assert vote.threshold == "majority_committee" and vote.result == "pass"
    assert vote.reported_counts == {"yea": 8, "nay": 3, "not voting": 0}
    assert Counter(c.position for c in vote.casts) == {"aye": 8, "nay": 3}
    assert not vote.count_failed


def test_a_member_recorded_after_the_vote_is_counted_as_missed() -> None:
    # 'Did Not Vote' with '(Y)': Campbell recorded an aye after the roll call; the page counts
    # the member in Total Missed, so the cast is not voting.
    vote = committee(75262)
    assert vote.counts == {"yea": 16, "nay": 0, "not voting": 1}
    assert [c.name_raw for c in vote.casts if c.position == "not_voting"] == ["Campbell, Daryl"]
    votes = [v for v in committee_snap(HB967).votes if v.motion_kind == "committee"]
    assert [v.motion for v in votes] == [
        "Favorable (Intergovernmental Affairs Subcommittee)",
        "Favorable With Committee Substitute (State Affairs Committee)",
    ]
    for v in votes:
        by = Counter(c.position for c in v.casts)
        assert (by["aye"], by["nay"], by["not_voting"]) == (
            v.reported_counts["yea"],
            v.reported_counts["nay"],
            v.reported_counts["not voting"],
        )


def test_names_that_do_not_add_up_fail_the_count_check() -> None:
    raw = body("committee-vote-77151.html").decode()
    raw = raw.replace('numeric-total">8<', 'numeric-total">9<', 1)  # Total Yeas: 9
    p = page(HB1D)
    vote = snapshot(p, {}, committee_votes={77151: read_committee_vote(raw.encode())}).votes[-1]
    assert vote.casts == () and vote.count_failed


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


def _seed_open_states_hb967(conn: Any) -> None:
    """CS/HB 967 of 2026 as Open States stored it: the floor roll calls with names, and the two
    House committee roll calls with their counts only, dated the meeting's day."""
    cur = conn.cursor()
    cur.execute("select min(id) from ingest.runs")
    run_id = cur.fetchone()[0]
    cur.execute(
        "insert into ingest.raw_objects (run_id, source, url, bytes, sha256, object_key)"
        " values (%s, 'openstates', 'os://k357', 0, sha256('k357'::bytea), 'openstates/k357')"
        " returning id",
        (run_id,),
    )
    raw_id = cur.fetchone()[0]
    conn.commit()
    live.ensure_session(conn, "2026")
    p = page(HB967)
    floor = {v.vote_id: read_floor_vote(body(f"vote-{v.vote_id}.html")) for v in p.votes}
    ours = snapshot(
        p, floor, committee_votes={r.vote_id: committee(r.vote_id) for r in p.committee_votes}
    )
    votes = []
    for i, v in enumerate(ours.votes):
        if v.motion_kind == "committee":
            c = v.reported_counts
            v = v.model_copy(
                update={
                    "casts": (),
                    "motion_kind": "other",
                    "threshold": "other",
                    "reported_counts": {"yes": c["yea"], "no": c["nay"], "not voting": 0},
                }
            )
        votes.append(v.model_copy(update={"source_key": f"ocd-vote/k357-{i}"}))
    os_snap = ours.model_copy(
        update={"source": "openstates", "source_key": "ocd-bill/k357-hb967", "votes": tuple(votes)}
    )
    commit_snapshot(
        conn, os_snap, run_id=run_id, run_kind="backfill", raw_object_id=raw_id, timezone=TZ
    )


def fill_routes() -> dict[str, Recorded]:
    """The walk from HB 967 to the frontier: HB 967, the site map for the ids between (not
    recorded; the walk only reads them), SR 1816 and the 2026D bills."""
    out = routes(SPECIAL_D, sessions=("2026D",))
    for name in (f"bill-{HB967}.html", "bill-84421.html"):
        out[str(MANIFEST[name]["url"])] = recorded(name)
    for bill_id in range(HB967 + 1, 84421):
        out[bill_url(bill_id)] = recorded(SITE_MAP)
    return out


@pytest.fixture
def seeded(conn: Any, store: LocalRawStore) -> Any:
    result = live.run_live(
        conn, ReplayHttp(routes(SPECIAL_D, sessions=("2026D",))), store, now=APR30, start_id=84422
    )
    assert result is not None and result.status == "succeeded", result and result.errors
    _seed_open_states_hb967(conn)
    return conn


def committee_rows(conn: Any) -> list[tuple[str, bool, Any, Any]]:
    cur = conn.cursor()
    cur.execute(
        "select v.source_key, v.removed_at is not null, v.replaced_by,"
        " (select jsonb_object_agg(p.position, p.n) from (select position, count(*) n"
        " from core.vote_casts c where c.vote_id = v.id group by position) p)"
        " from core.votes v join core.bills b on b.id = v.bill_id"
        " where b.bill_type = 'HB' and b.base_number = 967 and v.chamber_id = 'fl-lower'"
        " and (v.source_key like '%%committee-vote%%' or v.motion like 'Favorable%%')"
        " order by v.voted_on, v.source_key"
    )
    rows = [
        (str(k), bool(r), rb, json.loads(c) if isinstance(c, str) else c) for k, r, rb, c in cur
    ]
    conn.commit()
    return rows


def test_the_seed_has_the_production_gap(seeded: Any) -> None:
    assert live.castless(seeded) == {"2026/HB 967"}


def test_fill_casts_takes_over_the_counts_only_copies_silently(
    seeded: Any, store: LocalRawStore
) -> None:
    conn = seeded
    votes = count(conn, "select count(*) from core.votes where removed_at is null")
    http = ReplayHttp(fill_routes())
    result = live.fill_casts(conn, http, store, now=LATER, start=HB967)
    assert result.status == "succeeded", result.errors
    # A backfill run with no events, so no deliveries: every delivery comes from one event
    # (rule 5).
    assert run_kind(conn, result.run_id) == "backfill"
    assert run_events(conn, result.run_id) == []
    assert count(conn, "select count(*) from core.bill_events") == 0
    assert result.counts["bills_filled"] == 2  # HB 967 (castless) and HB 1D (held)
    # HB 967's two committee roll calls now have their members, and Open States' counts-only
    # copies point at them; no roll call is stored twice.
    rows = committee_rows(conn)
    named = {k: (removed, casts) for k, removed, _, casts in rows if "committee-vote" in k}
    assert named == {
        "2026/HB 967/committee-vote/75262": (False, {"aye": 16, "not_voting": 1}),
        "2026/HB 967/committee-vote/75508": (False, {"aye": 23, "not_voting": 3}),
    }
    for key, removed, replaced_by, casts in rows:
        if key.startswith("ocd-vote/"):
            assert removed and replaced_by is not None and casts is None
    assert live.castless(conn) == set()
    assert count(conn, "select count(*) from core.votes where removed_at is null") == votes
    # Every committee vote page was stored raw before it was parsed (rule 3).
    assert (
        count(conn, "select count(*) from ingest.raw_objects where url like %s", "%billvote%") == 3
    )


def test_a_second_fill_fetches_nothing(seeded: Any, store: LocalRawStore) -> None:
    conn = seeded
    live.fill_casts(conn, ReplayHttp(fill_routes()), store, now=LATER, start=HB967)
    http = ReplayHttp(fill_routes())
    result = live.fill_casts(conn, http, store, now=LATER, start=HB967)
    assert result.status == "succeeded" and http.urls == []
    assert run_events(conn, result.run_id) == []
    state = live.State.load(load_cursor(conn, SOURCE, FL).value)
    assert state.fill == {"next": 84428, "done": True}
    # HB 967 of 2026 is written, not followed: the live runs read only the bills in `ids`.
    assert "2026/HB 967" not in state.ids and "2026/HB 967" not in state.watch
    assert "2026/HB 967" not in state.pages and "2026D/HB 1" in state.pages
