"""K-255: relink_chambers finds its open votes, open bills, and unfilled casts per jurisdiction.

The three lookups used to join all of core.vote_casts (or core.bill_sponsors) to the chambers'
votes (or bills) in one statement, which production planned as a seq scan of the whole table
and which hit the 2-minute statement timeout on Utah. They now take the chambers' ids first and
read casts or sponsors `SCAN` ids a statement. These tests hold them to the old queries' results
on a fixture with several chambers, and check that the batches cover every id exactly once.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import date
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.pipeline import legislators
from kestrel_ingest.pipeline.legislators import (
    open_bills,
    open_votes,
    relink_chambers,
    unfilled_casts,
)
from test_k07_live_db import DB, HOST, admin_sql

from scripts.testing import scratch_db as scratch_dbs

# The queries as they were before K-255, the reference for the results.
OLD_OPEN_VOTES = """
select distinct c.vote_id::text from core.vote_casts c join core.votes v on v.id = c.vote_id
 where c.person_id is null and v.chamber_id = any(%s) and v.removed_at is null
   and (%s::date is null or v.voted_on >= %s::date)
"""
OLD_OPEN_BILLS = """
select distinct s.bill_id::text from core.bill_sponsors s
  join core.bills b on b.id = s.bill_id
  join core.sessions x on x.id = b.session_id
 where s.person_id is null and s.committee_id is null and s.entity = 'person'
   and b.jurisdiction_id in (select jurisdiction_id from core.chambers where id = any(%s))
   and (%s::date is null or x.end_date is null or x.end_date >= %s::date)
"""
OLD_UNFILLED = """
select c.vote_id::text, count(*) from core.vote_casts c join core.votes v on v.id = c.vote_id
 where c.person_id is not null and (c.party_at_vote is null or c.district_at_vote is null)
   and v.chamber_id = any(%s) and (%s::date is null or v.voted_on >= %s::date)
 group by c.vote_id
"""

JURISDICTION = {
    abbr: f"ocd-jurisdiction/country:us/state:{abbr}/government" for abbr in ("ms", "wa", "me")
}
CHAMBERS = [f"{abbr}-{side}" for abbr in JURISDICTION for side in ("lower", "upper")]
CHAMBER_SETS = [
    ["ms-lower"],
    ["ms-lower", "ms-upper"],
    ["wa-upper", "me-lower"],
    CHAMBERS,
    ["xx-lower"],  # no such chamber: nothing
]
SINCE = [None, date(2025, 1, 1), date(2025, 3, 1), date(2030, 1, 1)]


def one(cur: Any, sql: str, *params: Any) -> Any:
    cur.execute(sql, params)
    return cur.fetchone()[0]


def person(cur: Any, name: str) -> str:
    return str(
        one(
            cur,
            "insert into core.people (full_name, sort_name) values (%s, %s) returning id::text",
            name,
            name,
        )
    )


@pytest.fixture(scope="module")
def conn() -> Iterator[Any]:
    name = f"{DB}_t{uuid.uuid4().hex[:8]}"
    admin_sql(f'create database "{name}" template "{DB}"')
    c = pg8000.dbapi.connect(
        host=HOST, database=name, user="kestrel_normalizer", password="kestrel_normalizer"
    )
    try:
        for abbr in JURISDICTION:
            ensure_state(c, abbr)
        seed(c)
        c.commit()
        yield c
    finally:
        c.close()
        scratch_dbs.release(name)


def seed(conn: Any) -> None:
    """Per jurisdiction: an ended session and a current one; per chamber, seven to eleven votes
    across both, one of them removed, each with a different mix of casts; per session, bills
    whose sponsors are unlinked people, linked people, committees, and offices."""
    cur = conn.cursor()
    people = [person(cur, f"Member {i}") for i in range(6)]
    n = 0
    for j, (abbr, jurisdiction) in enumerate(JURISDICTION.items()):
        sessions = []
        for identifier, start, end in (
            ("2023", "2023-01-10", "2023-06-30"),
            ("2025", "2025-01-07", None),
        ):
            sessions.append(
                one(
                    cur,
                    "insert into core.sessions (jurisdiction_id, identifier, name, kind,"
                    " bill_numbering, start_date, end_date) values (%s, %s, %s, 'regular', true,"
                    " %s, %s) returning id::text",
                    jurisdiction,
                    identifier,
                    f"{identifier} Regular Session",
                    start,
                    end,
                )
            )
        for side_i, side in enumerate(("lower", "upper")):
            chamber = f"{abbr}-{side}"
            for k in range(7 + 2 * j + side_i):
                n += 1
                old = k % 4 == 0
                voted_on = date(2023, 3, 1 + k) if old else date(2025, 1 + k % 5, 2 + k)
                vote = one(
                    cur,
                    "insert into core.votes (session_id, chamber_id, voted_on, motion, motion_kind,"
                    " threshold, record_kind, source_key, removed_at) values (%s, %s, %s,"
                    " 'Final passage', 'passage', 'majority_elected', 'roll_call', %s, %s)"
                    " returning id::text",
                    sessions[0] if old else sessions[1],
                    chamber,
                    voted_on,
                    f"k255:{chamber}:{k}",
                    "2025-06-01T00:00:00Z" if k == 5 else None,
                )
                # (person index or None, party, district); a vote with k % 3 == 2 is all filled
                casts: list[tuple[int | None, str | None, str | None]] = []
                for p in range(1 + (k * 7 + j) % 6):
                    if k % 3 == 2:
                        casts.append((p, "Republican", str(p)))
                    else:
                        party = None if (p + k) % 2 else "Democratic"
                        district = None if (p + k) % 3 == 0 else str(p)
                        casts.append((p, party, district))
                if k % 2:
                    casts.append((None, None, None))  # an unlinked name
                for p_i, party, district in casts:
                    cur.execute(
                        "insert into core.vote_casts (vote_id, person_id, name_raw, position,"
                        " party_at_vote, district_at_vote) values (%s, %s, %s, 'aye', %s, %s)",
                        (
                            vote,
                            None if p_i is None else people[p_i],
                            f"Nobody {n}" if p_i is None else f"Member {p_i}",
                            party,
                            district,
                        ),
                    )
        for s_i, session_id in enumerate(sessions):
            for b in range(5 + j):
                bill = one(
                    cur,
                    "insert into core.bills (jurisdiction_id, session_id, bill_type, base_number,"
                    " identifier, title, stage, content_hash, changed_at) values (%s, %s, 'HB', %s,"
                    " %s, 'A bill', 'introduced', '\\x00'::bytea, now()) returning id::text",
                    jurisdiction,
                    session_id,
                    100 + b,
                    f"HB {100 + b}",
                )
                sponsors = [
                    (people[b % 6], "person"),  # linked
                    (None, "committee" if b % 2 else "office"),
                ]
                if (b + s_i) % 3:
                    sponsors.append((None, "person"))  # open
                for o, (pid, entity) in enumerate(sponsors):
                    cur.execute(
                        "insert into core.bill_sponsors (bill_id, person_id, name_raw, kind,"
                        " ordinal, entity) values (%s, %s, %s, 'primary', %s, %s)",
                        (bill, pid, f"Sponsor {o}", o, entity),
                    )


def old(conn: Any, sql: str, chambers: list[str], since: date | None) -> list[Any]:
    cur = conn.cursor()
    cur.execute(sql, (chambers, since, since))
    return sorted(tuple(r) if len(r) > 1 else r[0] for r in cur.fetchall())


def new(conn: Any, chambers: list[str], since: date | None) -> tuple[Any, Any, Any]:
    cur = conn.cursor()
    return (
        open_votes(cur, chambers, since),
        open_bills(cur, chambers, since),
        [tuple(r) for r in unfilled_casts(cur, chambers, since)],
    )


def test_the_fixture_has_each_kind_of_row(conn: Any) -> None:
    every = new(conn, CHAMBERS, None)
    assert all(len(rows) > 10 for rows in every)
    for sql in (OLD_UNFILLED, OLD_OPEN_BILLS):  # `since` drops some rows
        assert old(conn, sql, CHAMBERS, None) != old(conn, sql, CHAMBERS, date(2025, 1, 1))


@pytest.mark.parametrize("chambers", CHAMBER_SETS)
@pytest.mark.parametrize("since", SINCE)
def test_each_lookup_matches_the_old_query(
    conn: Any, chambers: list[str], since: date | None
) -> None:
    votes, bills, unfilled = new(conn, chambers, since)
    assert votes == old(conn, OLD_OPEN_VOTES, chambers, since)
    assert bills == old(conn, OLD_OPEN_BILLS, chambers, since)
    assert unfilled == [(v, int(c)) for v, c in old(conn, OLD_UNFILLED, chambers, since)]


class Recording:
    """A cursor that records each id list the batched statements receive."""

    def __init__(self, cur: Any) -> None:
        self.cur = cur
        self.batches: list[list[str]] = []

    def execute(self, sql: str, params: tuple[Any, ...]) -> None:
        if "= any(%s::uuid[])" in sql:
            self.batches.append(list(params[0]))
        self.cur.execute(sql, params)

    def fetchall(self) -> Any:
        return self.cur.fetchall()


@pytest.mark.parametrize("scan", [1, 2, 3, 7, 8, 9, 1000])
def test_the_batches_cover_every_id_once(
    conn: Any, monkeypatch: pytest.MonkeyPatch, scan: int
) -> None:
    expected = new(conn, CHAMBERS, None)
    monkeypatch.setattr(legislators, "SCAN", scan)
    chambers = ["ms-lower"]  # seven votes, one of them removed
    every = old(
        conn,
        "select id::text from core.votes where chamber_id = any(%s) and coalesce(%s, %s) is null",
        chambers,
        None,
    )
    live = [v for v in every if v not in removed(conn)]
    assert (len(every), len(live)) == (7, 6)

    for lookup, want in (
        (unfilled_casts, every),
        (open_votes, live),
    ):
        rec = Recording(conn.cursor())
        lookup(rec, chambers, None)
        assert [v for b in rec.batches for v in b] == want  # every id, once, in order
        assert all(1 <= len(b) <= scan for b in rec.batches)
        assert len(rec.batches) == -(-len(want) // scan)  # no empty or extra batch

    assert new(conn, CHAMBERS, None) == expected


def removed(conn: Any) -> set[str]:
    cur = conn.cursor()
    cur.execute("select id::text from core.votes where removed_at is not null")
    return {r[0] for r in cur.fetchall()}


@pytest.mark.parametrize("scan", [1, 4, 1000])
def test_the_catch_up_counts_match_the_old_queries(
    conn: Any, monkeypatch: pytest.MonkeyPatch, scan: int
) -> None:
    monkeypatch.setattr(legislators, "SCAN", scan)
    for chambers in CHAMBER_SETS:
        counts = relink_chambers(conn, chambers, None, dry_run=True, fill=True)
        filled = sum(int(c) for _, c in old(conn, OLD_UNFILLED, chambers, None))
        assert counts.get("casts_filled", 0) == filled
    conn.rollback()
