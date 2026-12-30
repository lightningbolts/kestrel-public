"""Who votes like whom (K-958, docs/decisions/0860-connections-votes.md): ml.member_vote_pairs.

The pair rule first, on hand-made roll calls, then the job against a scratch database: contested
floor roll calls only, a minimum compared, the party printed at the vote, a member who changed
chambers, a member who left, no write when nothing changed, and a full-size chamber in time.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Iterator
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ml.members import pairs
from kestrel_ml.members.pairs import MIN_COMPARED, RollCall, party_side, rank_pairs
from kestrel_ml.members.votes import refresh_votes
from test_members import DB, _admin, _connect

from scripts.testing import scratch_db as scratch_dbs

J = "ocd-jurisdiction/country:us/state:zz/government"
OLD = "00000000-0000-7000-8000-000000095823"
NEW = "00000000-0000-7000-8000-000000095825"


def pid(n: int) -> str:
    return f"00000000-0000-7000-8000-{n:012d}"


# --- the rule, with no database ---------------------------------------------------------------


def calls(rows: list[dict[str, str]], parties: list[str]) -> tuple[list[RollCall], list[str]]:
    """Roll calls newest first, each member's vote as a letter: 'a', 'n', or '-'."""
    out: list[RollCall] = []
    for i, row in enumerate(rows):
        for party in dict.fromkeys(parties):
            mine = [m for m, p in enumerate(parties) if p == party]
            out.append(
                RollCall(
                    f"v{i}",
                    party or None,
                    [m for m in mine if row["votes"][m] == "a"],
                    [m for m in mine if row["votes"][m] == "n"],
                )
            )
    return out, [f"v{i}" for i in range(len(rows))]


def test_ranks_by_the_share_of_the_same_votes() -> None:
    parties = ["Democratic", "Democratic", "Republican", "Republican"]
    # Member 1 always votes with 0; 2 on half of the roll calls; 3 never.
    rows = [{"votes": "aa" + ("a" if i % 2 else "n") + "n"} for i in range(30)]
    out = rank_pairs(4, *calls(rows, parties))
    mine = [(p.kind, p.other, p.same, p.compared) for p in out if p.person == 0]
    assert mine == [
        ("closest", 1, 30, 30),
        ("closest", 2, 15, 30),
        ("closest", 3, 0, 30),
        ("cross_party", 2, 15, 30),
        ("cross_party", 3, 0, 30),
    ]


def test_needs_twenty_compared() -> None:
    parties = ["Democratic", "Republican"]
    some = [{"votes": "an"} for _ in range(MIN_COMPARED - 1)]
    assert rank_pairs(2, *calls(some, parties)) == []
    # A roll call only one of them voted on is not compared.
    assert rank_pairs(2, *calls([*some, {"votes": "a-"}], parties)) == []
    assert len(rank_pairs(2, *calls([*some, {"votes": "aa"}], parties))) == 4


def test_furthest_never_repeats_a_listed_member() -> None:
    parties = ["Democratic"] * 6 + ["Republican"] * 6
    rows = [{"votes": "a" * 6 + "".join("a" if i % 6 > k else "n" for k in range(6))}
            for i in range(60)]  # fmt: skip
    out = [p for p in rank_pairs(12, *calls(rows, parties)) if p.person == 0]
    listed = {p.other for p in out if p.kind != "furthest"}
    apart = [p for p in out if p.kind == "furthest"]
    assert [len([p for p in out if p.kind == k]) for k in ("closest", "cross_party")] == [5, 5]
    assert apart and not listed & {p.other for p in apart}
    assert [p.rank for p in apart] == list(range(1, len(apart) + 1))


def test_the_party_is_the_one_on_the_newest_vote() -> None:
    # Member 0 voted as a Democrat until the newest roll call, and as a Republican there.
    rows = [{"votes": "aaa"} for _ in range(25)]
    old, votes = calls(rows, ["Democratic", "Democratic", "Republican"])
    newest = [c for c in old if c.vote != "v0"]
    newest += [RollCall("v0", "Democratic", [1], []), RollCall("v0", "Republican", [0, 2], [])]
    out = rank_pairs(3, newest, votes)
    assert [p.other for p in out if p.person == 0 and p.kind == "cross_party"] == [1]


def test_an_independent_is_in_no_cross_party_row() -> None:
    parties = ["Democratic", "Independent", "Republican"]
    out = rank_pairs(3, *calls([{"votes": "aaa"} for _ in range(25)], parties))
    cross = {(p.person, p.other) for p in out if p.kind == "cross_party"}
    assert cross == {(0, 2), (2, 0)}
    assert party_side("Democrat") == party_side("Democratic") == "dem"
    assert party_side("Nonpartisan") is None and party_side(None) is None


# --- the job ----------------------------------------------------------------------------------

CORE_SQL = f"""
insert into core.jurisdictions (id, kind, name, abbr, fips, timezone, legislature_name)
values ('{J}', 'state', 'Pairland', 'zz', '99', 'America/Los_Angeles', 'Pairland Legislature');
insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats) values
  ('zz-lower', '{J}', 'lower', 'House', 'Representative', 98),
  ('zz-upper', '{J}', 'upper', 'Senate', 'Senator', 49);
insert into core.sessions (id, jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
values ('{OLD}', '{J}', '2023-2024', '2023-24 session', 'biennium', true, '2023-01-09'),
       ('{NEW}', '{J}', '2025-2026', '2025-26 session', 'biennium', true, '2025-01-13');
"""


def su(db: str, sql: str, params: tuple[Any, ...] = ()) -> None:
    conn = _connect(db, "kestrel")
    try:
        conn.cursor().execute(sql, params)
        conn.commit()
    finally:
        conn.close()


def add_people(db: str, n: int, chamber: str = "zz-lower", start: int = 1) -> None:
    su(
        db,
        "insert into core.people (id, full_name, sort_name)"
        " select ('00000000-0000-7000-8000-' || lpad(g::text, 12, '0'))::uuid,"
        " 'Member ' || g, 'Member ' || g from generate_series(%s::int, %s::int) g",
        (start, start + n - 1),
    )
    su(
        db,
        "insert into core.person_roles (person_id, chamber_id, party, start_date)"
        " select ('00000000-0000-7000-8000-' || lpad(g::text, 12, '0'))::uuid, %s,"
        " case when g %% 2 = 1 then 'Democratic' else 'Republican' end, '2023-01-09'"
        " from generate_series(%s::int, %s::int) g",
        (chamber, start, start + n - 1),
    )


def add_votes(
    db: str, session: str, votes: list[str], *, chamber: str = "zz-lower", key: str = "k",
    day: str = "2025-02-01", kind: str = "roll_call", start: int = 1,
) -> None:  # fmt: skip
    """One roll call per string; its n-th letter is member (start + n)'s vote."""
    conn = _connect(db, "kestrel")
    try:
        cur = conn.cursor()
        for i, row in enumerate(votes):
            cur.execute(
                "insert into core.votes (session_id, chamber_id, voted_on, motion, motion_kind,"
                " threshold, record_kind, result, source_key)"
                " values (%s, %s, %s::date + %s::int, 'Final passage', 'passage',"
                " 'majority_voting', %s, 'pass', %s) returning id",
                (session, chamber, day, i, kind, f"k958/{key}/{i}"),
            )
            vote = str(cur.fetchone()[0])
            for m, letter in enumerate(row):
                n = start + m
                position = {"a": "aye", "n": "nay", "p": "paired_aye", "-": "excused"}[letter]
                cur.execute(
                    "insert into core.vote_casts (vote_id, person_id, name_raw, position,"
                    " party_at_vote) values (%s, %s, 'x', %s, %s)",
                    (vote, pid(n), position, "Democratic" if n % 2 else "Republican"),
                )
        conn.commit()
    finally:
        conn.close()


def rows(conn: Any) -> dict[tuple[str, str], list[tuple[str, int, int]]]:
    cur = conn.cursor()
    cur.execute(
        "select person_id::text, kind, other_id::text, same, compared"
        " from ml.member_vote_pairs where jurisdiction_id = %s order by person_id, kind, rank",
        (J,),
    )
    out: dict[tuple[str, str], list[tuple[str, int, int]]] = {}
    for p, kind, o, same, compared in cur.fetchall():
        out.setdefault((p, kind), []).append((o, same, compared))
    conn.commit()
    return out


def versions(conn: Any) -> list[tuple[Any, ...]]:
    """Each stored row's transaction id: a rewrite of the same values changes it."""
    cur = conn.cursor()
    cur.execute(
        "select person_id::text, kind, rank, xmin::text from ml.member_vote_pairs"
        " where jurisdiction_id = %s",
        (J,),
    )
    out = sorted(tuple(r) for r in cur.fetchall())
    conn.commit()
    return out


def roster_versions(conn: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(
        "select chamber_id, xmin::text from ml.member_pair_rosters"
        " where jurisdiction_id = %s order by 1",
        (J,),
    )
    out = [tuple(r) for r in cur.fetchall()]
    conn.commit()
    return out


@pytest.fixture
def db() -> Iterator[str]:
    name = f"{DB}_vp{uuid.uuid4().hex[:8]}"
    _admin(f'create database "{name}" template "{DB}"')
    try:
        su(name, CORE_SQL)
        yield name
    finally:
        scratch_dbs.release(name)


@pytest.fixture
def ml(db: str) -> Iterator[Any]:
    conn = _connect(db, "kestrel_ml")
    try:
        yield conn
    finally:
        conn.close()


def test_counts_contested_floor_votes_only(ml: Any, db: str) -> None:
    add_people(db, 10)
    add_votes(db, NEW, ["aaaaannnnn"] * 20, key="split")
    # Unanimous, 10 to 0: not contested. 9 to 1 is exactly a tenth, and counts.
    add_votes(db, NEW, ["aaaaaaaaaa"] * 15, key="all", day="2025-04-01")
    add_votes(db, NEW, ["aaaaaaaaan"] * 2, key="tenth", day="2025-05-01")
    # A paired vote is not an aye or a nay, and a committee report is not a floor vote.
    add_votes(db, NEW, ["pannnannnn"], key="paired", day="2025-06-01")
    add_votes(db, NEW, ["anananana-"] * 9, key="report", day="2025-07-01", kind="committee_report")
    refresh_votes(ml)
    got = rows(ml)
    assert (pid(2), 22, 22) in got[(pid(1), "closest")]
    assert (pid(3), 22, 23) in got[(pid(2), "closest")]
    # Member 10 voted against member 1 on every split and on both tenths.
    assert (pid(10), 0, 22) in got[(pid(1), "cross_party")]


def test_too_few_contested_votes_give_no_rows(ml: Any, db: str) -> None:
    add_people(db, 6)
    add_votes(db, NEW, ["aaannn"] * (MIN_COMPARED - 1))
    refresh_votes(ml)
    assert rows(ml) == {}


def test_an_early_session_keeps_the_last_ones_pairs(ml: Any, db: str) -> None:
    add_people(db, 6)
    add_votes(db, OLD, ["aaannn"] * 25, key="old", day="2023-02-01")
    add_votes(db, NEW, ["ananan"] * 5, key="new")
    refresh_votes(ml)
    assert {c for r in rows(ml).values() for _, _, c in r} == {25}
    add_votes(db, NEW, ["ananan"] * 20, key="more", day="2025-03-01")
    refresh_votes(ml, everything=True)
    got = rows(ml)
    # The new session has 25 of its own now: member 1 votes with 3 and 5, not 2.
    assert {o for o, s, c in got[(pid(1), "closest")] if s == c} == {pid(3), pid(5)}


def test_a_member_who_changed_chambers_is_compared_in_the_new_one(ml: Any, db: str) -> None:
    add_people(db, 5)
    add_people(db, 5, "zz-upper", start=11)
    add_votes(db, NEW, ["aaann"] * 25, key="house")
    add_votes(db, NEW, ["aaann"] * 25, key="senate", chamber="zz-upper", start=11)
    refresh_votes(ml)
    assert {o for o, _, _ in rows(ml)[(pid(1), "closest")]} <= {pid(n) for n in range(2, 6)}
    su(db, "update core.person_roles set end_date = current_date where person_id = %s", (pid(1),))
    su(
        db,
        "insert into core.person_roles (person_id, chamber_id, party, start_date)"
        " values (%s, 'zz-upper', 'Democratic', current_date)",
        (pid(1),),
    )
    refresh_votes(ml, everything=True)
    got = rows(ml)
    # No Senate votes yet, so no rows, and no House member is compared with them any more.
    assert not any(p == pid(1) for p, _ in got)
    assert not any(o == pid(1) for r in got.values() for o, _, _ in r)


def test_a_member_who_left_loses_their_rows(ml: Any, db: str) -> None:
    add_people(db, 6)
    add_votes(db, NEW, ["aaannn"] * 25)
    refresh_votes(ml)
    assert (pid(2), "closest") in rows(ml)
    su(db, "update core.person_roles set end_date = current_date where person_id = %s", (pid(2),))
    # Only an old session was recounted: the seat change alone is enough to count the chamber.
    pairs.refresh_pairs(ml, J, [OLD])
    ml.commit()
    got = rows(ml)
    assert (pid(1), "closest") in got
    assert not any(p == pid(2) or any(o == pid(2) for o, _, _ in r) for (p, _), r in got.items())


def test_a_returning_member_is_compared_again(ml: Any, db: str) -> None:
    add_people(db, 6)
    add_votes(db, NEW, ["aaannn"] * 25)
    su(db, "update core.person_roles set end_date = current_date where person_id = %s", (pid(2),))
    refresh_votes(ml)
    assert not any(p == pid(2) for p, _ in rows(ml))
    su(db, "update core.person_roles set end_date = null where person_id = %s", (pid(2),))
    # Only an old session was recounted, and everyone stored still sits.
    assert pairs.refresh_pairs(ml, J, [OLD]) > 0
    ml.commit()
    got = rows(ml)
    assert (pid(1), 25, 25) in got[(pid(2), "closest")]
    assert (pid(2), 25, 25) in got[(pid(1), "closest")]
    # The same members again: nothing is counted or written.
    before = versions(ml), roster_versions(ml)
    assert pairs.refresh_pairs(ml, J, [OLD]) == 0
    ml.commit()
    assert (versions(ml), roster_versions(ml)) == before


def test_a_member_with_no_votes_is_counted_for_once(
    ml: Any, db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A new member with too few votes gets no pair, and must not cause a recount every time."""
    add_people(db, 6)
    add_votes(db, NEW, ["aaannn"] * 25)
    refresh_votes(ml)
    add_people(db, 1, start=7)
    assert pairs.refresh_pairs(ml, J, [OLD]) == 0
    ml.commit()

    def fail(*_: Any) -> Any:
        raise AssertionError("counted a chamber whose members did not change")

    monkeypatch.setattr(pairs, "_contested", fail)
    assert pairs.refresh_pairs(ml, J, [OLD]) == 0
    ml.commit()


# --- the newest breaks -------------------------------------------------------------------------


def newest(conn: Any, person: str) -> list[tuple[str, str]]:
    """The member's kept breaks as (roll call, transaction id), newest first."""
    cur = conn.cursor()
    cur.execute(
        "select v.source_key, b.xmin::text from ml.member_newest_breaks b"
        " join core.votes v on v.id = b.vote_id and v.voted_on = b.voted_on"
        " where b.person_id = %s order by b.voted_on desc, v.day_seq desc nulls last",
        (person,),
    )
    out = [(k, x) for k, x in cur.fetchall()]
    conn.commit()
    return out


def test_keeps_the_newest_breaks_on_bills(ml: Any, db: str) -> None:
    add_people(db, 6)
    su(
        db,
        "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
        " base_number, identifier, title, stage, content_hash, changed_at)"
        " values (%s, %s, 'zz-lower', 'HB', 1, 'HB 1', 'A bill', 'introduced', '\\x00', now())",
        (J, NEW),
    )
    # Members 1, 3 and 5 are one party: member 1 breaks on the first twelve, then never again.
    add_votes(db, NEW, ["nnanan"] * 12, key="broke")
    add_votes(db, NEW, ["anannn"] * 30, key="with", day="2025-03-01")
    su(db, "update core.votes set bill_id = (select id from core.bills)")
    # The newest break is on no bill, so it is not one the explorer can draw.
    su(db, "update core.votes set bill_id = null where source_key = 'k958/broke/11'")
    # Two on one day: the source's order decides which is kept.
    su(
        db,
        "update core.votes set voted_on = '2025-02-04', day_seq = right(source_key, 1)::int"
        " where source_key in ('k958/broke/2', 'k958/broke/3')",
    )
    refresh_votes(ml)
    first = newest(ml, pid(1))
    assert [k for k, _ in first] == [f"k958/broke/{i}" for i in range(10, 2, -1)]
    # Unchanged: no row is written.
    refresh_votes(ml, everything=True)
    assert newest(ml, pid(1)) == first
    # One corrected vote: one row out, the next newest in, and the other seven untouched.
    su(
        db,
        "update core.vote_casts c set position = 'aye' from core.votes v"
        " where v.id = c.vote_id and v.source_key = 'k958/broke/10' and c.person_id = %s",
        (pid(1),),
    )
    refresh_votes(ml, everything=True)
    after = newest(ml, pid(1))
    assert [k for k, _ in after] == [f"k958/broke/{i}" for i in range(9, 1, -1)]
    assert after[:7] == first[1:]


def test_unchanged_votes_write_nothing(ml: Any, db: str) -> None:
    add_people(db, 8)
    add_votes(db, NEW, ["aaannnaa", "anananan", "aannaann"] * 10)
    refresh_votes(ml)
    before = versions(ml), roster_versions(ml)
    assert all(before)
    refresh_votes(ml, everything=True)
    assert (versions(ml), roster_versions(ml)) == before
    assert pairs.refresh_pairs(ml, J, [NEW]) == 0
    ml.commit()


def test_an_older_sessions_recount_reads_no_casts(
    ml: Any, db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    add_people(db, 6)
    add_votes(db, NEW, ["aaannn"] * 25)
    refresh_votes(ml)

    def fail(*_: Any) -> Any:
        raise AssertionError("read the casts of a session that did not change")

    monkeypatch.setattr(pairs, "_contested", fail)
    assert pairs.refresh_pairs(ml, J, [OLD]) == 0
    ml.commit()


def test_a_legislature_that_is_gone_leaves_no_rows(ml: Any, db: str) -> None:
    gone = "k958-gone"
    su(
        db,
        "insert into ml.member_vote_pairs values (%s, %s, %s, 'xx-lower', %s, 20, 21,"
        " 'closest', 1)",
        (pid(1), pid(2), NEW, gone),
    )
    su(db, "insert into ml.member_pair_rosters values ('xx-lower', %s, '{}')", (gone,))
    su(
        db,
        "insert into ml.member_newest_breaks values (%s, %s, '2025-02-01', %s, %s)",
        (pid(1), NEW, pid(3), gone),
    )
    refresh_votes(ml)
    cur = ml.cursor()
    for table in ("member_vote_pairs", "member_pair_rosters", "member_newest_breaks"):
        cur.execute(f"select count(*) from ml.{table} where jurisdiction_id = %s", (gone,))
        assert cur.fetchone()[0] == 0, table
    ml.commit()


def test_the_web_role_may_read_but_not_write(db: str) -> None:
    web = _connect(db, "kestrel_web")
    try:
        cur = web.cursor()
        cur.execute("select count(*) from ml.member_vote_pairs")
        web.rollback()
        with pytest.raises(pg8000.dbapi.DatabaseError):
            cur.execute("delete from ml.member_vote_pairs")
        web.rollback()
    finally:
        web.close()


def test_a_full_chamber_is_counted_in_time(ml: Any, db: str) -> None:
    """400 members on 1,500 roll calls, half of them contested: under 20 seconds."""
    add_people(db, 400)
    su(
        db,
        "insert into core.votes (session_id, chamber_id, voted_on, motion, motion_kind, threshold,"
        " record_kind, result, source_key) select %s, 'zz-lower', '2025-02-01'::date + (g / 10),"
        " 'Final passage', 'passage', 'majority_voting', 'roll_call', 'pass', 'k958/scale/' || g"
        " from generate_series(1, 1500) g",
        (NEW,),
    )
    su(
        db,
        "insert into core.vote_casts (vote_id, person_id, name_raw, position, party_at_vote)"
        " select v.id, p.id, 'x',"
        " case when v.n % 2 = 0 or (p.n % 2 = 1) <> (p.n * v.n % 11 = 0) then 'aye'"
        " else 'nay' end, case when p.n % 2 = 1 then 'Democratic' else 'Republican' end"
        " from (select id, substr(source_key, 12)::int as n from core.votes"
        "        where source_key like 'k958/scale/%') v"
        " cross join (select g as n,"
        "   ('00000000-0000-7000-8000-' || lpad(g::text, 12, '0'))::uuid as id"
        "               from generate_series(1, 400) g) p",
    )
    su(db, "analyze core.votes")
    su(db, "analyze core.vote_casts")
    started = time.monotonic()
    written = pairs.refresh_pairs(ml, J, [NEW])
    ml.commit()
    took = time.monotonic() - started
    print(f"400 members by 1,500 roll calls: {took:.2f} s, {written} rows")
    assert written == 400 * (5 + 5 + 3)
    assert took < 20
    assert pairs.refresh_pairs(ml, J, [NEW]) == 0
    ml.commit()
