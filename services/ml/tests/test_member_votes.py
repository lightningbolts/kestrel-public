"""The voting-record counts (K-192, docs/decisions/0279-person-page-reads.md):
ml.member_session_votes and ml.member_party_breaks against the live counts of
core.vote_cast_flags, which the person page read before, and ml.member_party_unity against
core.party_unity, which the workspace vote and chamber pages read before (K-462, decision 0515).

Each test runs in a scratch database copied from the migrated one, seeded with
fixtures/members_seed.sql and fixtures/member_votes_seed.sql as the local superuser (standing in
for the normalizer); the job runs as kestrel_ml, the only writer of `ml` (AGENTS.md rule 2).
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ml.members.votes import VOTES_LOCK_KEY, refresh_votes
from test_members import ANA, BEN, CAL, DB, SEED, _admin, _connect

from scripts.testing import scratch_db as scratch_dbs

WA = "ocd-jurisdiction/country:us/state:wa/government"
US = "ocd-jurisdiction/country:us/government"
S25 = "00000000-0000-7000-8000-000000000a25"
S23 = "00000000-0000-7000-8000-000000000a23"
S119 = "00000000-0000-7000-8000-000000000119"
DEE = "00000000-0000-7000-8000-000000000104"  # a Democrat
IAN = "00000000-0000-7000-8000-000000000105"  # an independent: never breaks with a party

VOTES = Path(__file__).resolve().parent / "fixtures" / "member_votes_seed.sql"

# The counts the voting record made on open before K-192 (lib/data/voteRecord.ts), from the view.
LIVE_SQL = """
select f.person_id::text, f.session_id::text, count(*)::int, max(f.voted_on),
       count(*) filter (where f.position in ('aye', 'paired_aye'))::int,
       count(*) filter (where f.position in ('nay', 'paired_nay'))::int,
       count(*) filter (where f.position not in ('aye', 'paired_aye', 'nay', 'paired_nay'))::int,
       count(*) filter (where f.broke_with_party)::int
  from core.vote_cast_flags f
 where f.person_id is not null
 group by f.person_id, f.session_id
"""

STORED_SQL = """
select person_id::text, session_id::text, roll_calls, last_voted_on, aye, nay, not_voting, broke
  from ml.member_session_votes
"""


# Party unity as core.party_unity works it out on open (K-462, decision 0515), and as stored.
LIVE_UNITY_SQL = """
select person_id::text, session_id::text, chamber_id, with_party, eligible, broke_with_party, unity
  from core.party_unity
"""

STORED_UNITY_SQL = """
select person_id::text, session_id::text, chamber_id, with_party, eligible, broke_with_party, unity
  from ml.member_party_unity
"""


def _unity(conn: Any, sql: str) -> dict[tuple[str, str, str], tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql)
    out = {(r[0], r[1], r[2]): tuple(r[3:]) for r in cur.fetchall()}
    conn.commit()
    return out


def _rows(conn: Any, sql: str) -> dict[tuple[str, str], tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql)
    out = {(r[0], r[1]): tuple(r[2:]) for r in cur.fetchall()}
    conn.commit()
    return out


def _breaks(conn: Any) -> set[tuple[str, str, str]]:
    cur = conn.cursor()
    cur.execute(
        "select person_id::text, session_id::text, vote_id::text from ml.member_party_breaks"
    )
    out = {tuple(r) for r in cur.fetchall()}
    conn.commit()
    return out


# A live run for a legislature that recorded one event, on one of its bills (decision 0373).
EVENT_RUN_SQL = """
with r as (
  insert into ingest.runs (adapter, jurisdiction_id, kind, status, finished_at, code_version)
  values ('wa-wslws', %s, 'live', 'succeeded', now(), 'test') returning id
)
select core.record_event(b.id, 'action.added', 'test:' || b.id, current_date, '{}'::jsonb, r.id)
  from r, core.bills b join core.sessions s on s.id = b.session_id
 where s.jurisdiction_id = %s
 order by s.start_date desc nulls last, b.id  -- the newest session's: the counts checked are its
 limit 1
"""


def _su(db: str, sql: str, params: tuple[Any, ...] = ()) -> None:
    su = _connect(db, "kestrel")
    try:
        su.cursor().execute(sql, params)
        su.commit()
    finally:
        su.close()


@pytest.fixture
def db() -> Iterator[str]:
    name = f"{DB}_mem{uuid.uuid4().hex[:8]}"
    _admin(f'create database "{name}" template "{DB}"')
    try:
        su = _connect(name, "kestrel")
        try:
            su.cursor().execute(SEED.read_text())
            su.cursor().execute(VOTES.read_text())
            su.commit()
        finally:
            su.close()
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


def test_counts_match_the_live_view(ml: Any) -> None:
    result = refresh_votes(ml)
    assert result is not None and set(result.counted) == {WA, US}
    stored = _rows(ml, STORED_SQL)
    assert stored == _rows(ml, LIVE_SQL)
    # The figures the cases above name. Ana in 2025-26: four roll calls (the report and the
    # removed one are left out), aye 1 (paired), nay 2, excused 1, and one break (w2).
    assert stored[(ANA, S25)][0:1] + stored[(ANA, S25)][2:] == (4, 1, 2, 1, 1)
    assert stored[(DEE, S25)][2:] == (4, 0, 0, 0)
    assert stored[(IAN, S25)][2:] == (0, 1, 0, 0)
    assert stored[(ANA, S23)][2:] == (1, 0, 0, 0)
    assert stored[(BEN, S23)][2:] == (0, 1, 0, 0)
    assert stored[(CAL, S119)][0] == 1
    assert _breaks(ml) == {(ANA, S25, "00000000-0000-7000-8000-00000000f002")}


def test_party_unity_matches_the_view(ml: Any) -> None:
    """The workspace vote and chamber pages read ml.member_party_unity instead of the
    core.party_unity view, which timed out on a U.S. House roll call (K-462): the stored rows are
    the view's, row for row."""
    assert _unity(ml, STORED_UNITY_SQL) == {}
    refresh_votes(ml)
    stored = _unity(ml, STORED_UNITY_SQL)
    assert stored == _unity(ml, LIVE_UNITY_SQL)
    # Ana broke on w2, the one 2025 roll call where her party had a majority and she voted aye
    # or nay; Dee voted with it on w2, w3, and w4; Ben alone made his party's majority on w7.
    # Ian, an independent, and anyone whose party never had a majority, have no row.
    assert stored[(ANA, S25, "wa-lower")] == (0, 1, 1, Decimal("0.0000"))
    assert stored[(DEE, S25, "wa-lower")] == (3, 3, 0, Decimal("1.0000"))
    assert stored[(BEN, S23, "wa-lower")] == (1, 1, 0, Decimal("1.0000"))
    assert not any(k[0] == IAN for k in stored)
    assert (ANA, S23, "wa-lower") not in stored  # w7 was a tie among the Democrats


def test_party_unity_adds_up_across_batches(ml: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """A session counted in batches of whole roll calls (decision 0378) gives the same unity as
    one count: each batch adds its roll calls into the member's row."""
    from kestrel_ml.members import votes

    monkeypatch.setattr(votes, "VOTE_BATCH", 1)
    refresh_votes(ml)
    assert _unity(ml, STORED_UNITY_SQL) == _unity(ml, LIVE_UNITY_SQL)
    assert _rows(ml, STORED_SQL) == _rows(ml, LIVE_SQL)


def test_recounts_only_a_legislature_with_a_new_run(ml: Any, db: str) -> None:
    refresh_votes(ml)
    # A new cast with no run behind it is not seen until a run for Washington finishes.
    _su(
        db,
        "insert into core.vote_casts (vote_id, person_id, name_raw, position, party_at_vote)"
        " values ('00000000-0000-7000-8000-00000000f004', %s, 'Fox', 'nay', 'Independent')",
        (IAN,),
    )
    quiet = refresh_votes(ml)
    assert quiet is not None and quiet.counted == [] and set(quiet.unchanged) == {WA, US}
    assert _rows(ml, STORED_SQL)[(IAN, S25)][0] == 1
    # A text-worker run changes nothing a count reads.
    _su(
        db,
        "insert into ingest.runs (adapter, kind, status, finished_at, code_version)"
        " values ('bill-text', 'live', 'succeeded', now(), 'test')",
    )
    assert refresh_votes(ml).counted == []  # type: ignore[union-attr]
    # A live run for Washington that recorded no event changed nothing (decision 0373).
    _su(
        db,
        "insert into ingest.runs"
        " (adapter, jurisdiction_id, kind, status, finished_at, code_version)"
        " values ('wa-wslws', %s, 'live', 'succeeded', now(), 'test')",
        (WA,),
    )
    assert refresh_votes(ml).counted == []  # type: ignore[union-attr]
    # One that recorded an event did.
    _su(db, EVENT_RUN_SQL, (WA, WA))
    again = refresh_votes(ml)
    assert again is not None and again.counted == [WA]
    assert _rows(ml, STORED_SQL)[(IAN, S25)][0] == 2
    assert _rows(ml, STORED_SQL) == _rows(ml, LIVE_SQL)
    assert _unity(ml, STORED_UNITY_SQL) == _unity(ml, LIVE_UNITY_SQL)


def test_a_finished_backfill_recounts_its_legislature(ml: Any, db: str) -> None:
    """A backfill records no events (rule 5): its legislature counts again once it ends, not
    while it runs."""
    refresh_votes(ml)
    _su(
        db,
        "insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)"
        " values ('wa-wslws', %s, 'backfill', 'running', 'test')",
        (WA,),
    )
    assert refresh_votes(ml).counted == []  # type: ignore[union-attr]
    _su(
        db,
        "update ingest.runs set status = 'succeeded', finished_at = now() where kind = 'backfill'",
    )
    assert refresh_votes(ml).counted == [WA]  # type: ignore[union-attr]


def test_a_day_old_count_is_counted_again(ml: Any, db: str) -> None:
    """What changes with no event and no backfill waits a day at most."""
    refresh_votes(ml)
    _su(
        db,
        "update ml.member_vote_refreshes set refreshed_at = now() - interval '25 hours'"
        " where jurisdiction_id = %s",
        (WA,),
    )
    assert refresh_votes(ml).counted == [WA]  # type: ignore[union-attr]


def test_each_session_is_counted_in_its_own_statement(ml: Any) -> None:
    """The statement timeout applies to one session's casts, not a whole legislature's
    (decision 0373)."""
    from kestrel_ml.members import votes

    seen: list[list[str]] = []

    class _Cur:
        def __init__(self, cur: Any) -> None:
            self._cur = cur

        def execute(self, sql: str, args: Any = ()) -> Any:
            if sql is votes.COUNT_SQL:
                seen.append(list(args[0]))
            return self._cur.execute(sql, args)

        def __getattr__(self, name: str) -> Any:
            return getattr(self._cur, name)

    class _Conn:
        def cursor(self) -> Any:
            return _Cur(ml.cursor())

        def __getattr__(self, name: str) -> Any:
            return getattr(ml, name)

    votes.count_jurisdiction(_Conn(), WA)
    ml.commit()
    assert sorted(s for (s,) in seen) == sorted([S25, S23])
    assert _rows(ml, STORED_SQL) == {k: v for k, v in _rows(ml, LIVE_SQL).items() if k[1] != S119}


def test_all_votes_recounts_every_legislature(ml: Any) -> None:
    refresh_votes(ml)
    result = refresh_votes(ml, everything=True)
    assert result is not None and set(result.counted) == {WA, US}


def test_exits_when_another_count_holds_the_lock(ml: Any, db: str) -> None:
    other = _connect(db, "kestrel_ml")
    try:
        other.cursor().execute("select pg_advisory_lock(%s)", (VOTES_LOCK_KEY,))
        assert refresh_votes(ml) is None
        assert _rows(ml, STORED_SQL) == {}
    finally:
        other.close()


def test_the_web_role_may_read_but_not_write(db: str) -> None:
    web = _connect(db, "kestrel_web")
    try:
        cur = web.cursor()
        for table in (
            "member_session_votes",
            "member_party_breaks",
            "member_vote_refreshes",
            "member_party_unity",
        ):
            cur.execute(f"select count(*) from ml.{table}")
            web.rollback()
            with pytest.raises(pg8000.dbapi.DatabaseError):
                cur.execute(f"delete from ml.{table}")
            web.rollback()
    finally:
        web.close()
