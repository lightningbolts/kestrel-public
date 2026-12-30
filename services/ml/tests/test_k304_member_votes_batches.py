"""K-304: the voting-record count reads each session in batches of at most VOTE_BATCH roll calls
(docs/decisions/0378-member-votes-in-batches.md), and gives the rows the single statement per
session of decision 0373 gave.

The fixture adds roll calls to fixtures/member_votes_seed.sql so that, with VOTE_BATCH patched to
3, both Washington sessions take more than one batch, Ana breaks with her party in two batches
of 2025-26, and the paired, not-voting and independent cases of the seed fall across batches.
"""

from __future__ import annotations

from typing import Any

import pytest
from kestrel_ml.members import votes
from kestrel_ml.members.votes import refresh_votes
from test_member_votes import DEE, IAN, LIVE_SQL, S23, S25, US, WA, _su
from test_member_votes import db as db  # noqa: F401 (the fixture)
from test_member_votes import ml as ml  # noqa: F401 (the fixture)
from test_members import ANA, BEN, CAL

# The count of main before K-304 (decision 0373), one statement per session, kept here as the
# reference the batches must equal.
SINGLE_SQL = """
with x as materialized (
  select v.session_id, v.voted_on, c.vote_id, c.person_id, c.position, c.party_at_vote
    from core.votes v
    join core.vote_casts c on c.vote_id = v.id
   where v.session_id = any(%s::uuid[]) and v.removed_at is null and v.record_kind = 'roll_call'
),
majority as (
  select x.vote_id, x.party_at_vote,
         case when count(*) filter (where x.position = 'aye')
                   > count(*) filter (where x.position = 'nay') then 'aye'
              when count(*) filter (where x.position = 'nay')
                   > count(*) filter (where x.position = 'aye') then 'nay'
         end as majority
    from x
   where x.party_at_vote is not null and x.party_at_vote !~* '^(independent|nonpartisan|no party)'
   group by x.vote_id, x.party_at_vote
),
flagged as materialized (
  select x.person_id, x.session_id, x.voted_on, x.vote_id, x.position,
         (x.position in ('aye', 'nay') and m.majority is not null
          and x.position <> m.majority) as broke
    from x
    left join majority m on m.vote_id = x.vote_id and m.party_at_vote = x.party_at_vote
   where x.person_id is not null
),
breaks as (
  insert into ml.member_party_breaks (person_id, session_id, vote_id, jurisdiction_id)
  select f.person_id, f.session_id, f.vote_id, %s from flagged f where f.broke
)
insert into ml.member_session_votes (person_id, session_id, jurisdiction_id, roll_calls,
                                     last_voted_on, aye, nay, not_voting, broke, computed_at)
select f.person_id, f.session_id, %s, count(*)::int, max(f.voted_on),
       count(*) filter (where f.position in ('aye', 'paired_aye'))::int,
       count(*) filter (where f.position in ('nay', 'paired_nay'))::int,
       count(*) filter (where f.position not in ('aye', 'paired_aye', 'nay', 'paired_nay'))::int,
       count(*) filter (where f.broke)::int,
       now()
  from flagged f
 group by f.person_id, f.session_id
"""

# More Washington roll calls, ids after the seed's f001 to f007.
#   f008 (2025): Ana nay, Dee aye, the unlinked Democrat aye -> Ana breaks again, in batch 2.
#   f009 (2025): Ana paired_nay, Dee nay, Ian aye -> Ian (independent) never breaks.
#   f00a (2025): Ana absent, Dee nay -> not voting.
#   f00b to f00d (2023): Ana aye, Ben nay twice and excused once; Ben's party has only him.
#   f00e (2023): Cal nay against Ana and a third Democrat, aye -> Cal breaks, in batch 2.
EXTRA_SQL = f"""
insert into core.votes (id, session_id, chamber_id, voted_on, motion, motion_kind, threshold,
                        record_kind, result, source_key)
values
  ('00000000-0000-7000-8000-00000000f008', '{S25}', 'wa-lower', '2025-03-01', 'Final passage',
   'passage', 'majority_voting', 'roll_call', 'pass', 'test/k304/8'),
  ('00000000-0000-7000-8000-00000000f009', '{S25}', 'wa-lower', '2025-03-02', 'Final passage',
   'passage', 'majority_voting', 'roll_call', 'pass', 'test/k304/9'),
  ('00000000-0000-7000-8000-00000000f00a', '{S25}', 'wa-lower', '2025-03-03', 'Final passage',
   'passage', 'majority_voting', 'roll_call', 'pass', 'test/k304/a'),
  ('00000000-0000-7000-8000-00000000f00b', '{S23}', 'wa-lower', '2023-03-02', 'Final passage',
   'passage', 'majority_voting', 'roll_call', 'pass', 'test/k304/b'),
  ('00000000-0000-7000-8000-00000000f00c', '{S23}', 'wa-lower', '2023-03-03', 'Final passage',
   'passage', 'majority_voting', 'roll_call', 'pass', 'test/k304/c'),
  ('00000000-0000-7000-8000-00000000f00d', '{S23}', 'wa-lower', '2023-03-04', 'Final passage',
   'passage', 'majority_voting', 'roll_call', 'pass', 'test/k304/d'),
  ('00000000-0000-7000-8000-00000000f00e', '{S23}', 'wa-lower', '2023-03-05', 'Final passage',
   'passage', 'majority_voting', 'roll_call', 'pass', 'test/k304/e');
insert into core.vote_casts (vote_id, person_id, name_raw, position, party_at_vote) values
  ('00000000-0000-7000-8000-00000000f008', '{ANA}', 'Moreno', 'nay', 'Democratic'),
  ('00000000-0000-7000-8000-00000000f008', '{DEE}', 'Park', 'aye', 'Democratic'),
  ('00000000-0000-7000-8000-00000000f008', null, 'Unlinked', 'aye', 'Democratic'),
  ('00000000-0000-7000-8000-00000000f009', '{ANA}', 'Moreno', 'paired_nay', 'Democratic'),
  ('00000000-0000-7000-8000-00000000f009', '{DEE}', 'Park', 'nay', 'Democratic'),
  ('00000000-0000-7000-8000-00000000f009', '{IAN}', 'Fox', 'aye', 'Independent'),
  ('00000000-0000-7000-8000-00000000f00a', '{ANA}', 'Moreno', 'absent', 'Democratic'),
  ('00000000-0000-7000-8000-00000000f00a', '{DEE}', 'Park', 'nay', 'Democratic'),
  ('00000000-0000-7000-8000-00000000f00b', '{ANA}', 'Moreno', 'aye', 'Democratic'),
  ('00000000-0000-7000-8000-00000000f00b', '{BEN}', 'Ortiz', 'nay', 'Republican'),
  ('00000000-0000-7000-8000-00000000f00c', '{ANA}', 'Moreno', 'aye', 'Democratic'),
  ('00000000-0000-7000-8000-00000000f00c', '{BEN}', 'Ortiz', 'nay', 'Republican'),
  ('00000000-0000-7000-8000-00000000f00d', '{ANA}', 'Moreno', 'aye', 'Democratic'),
  ('00000000-0000-7000-8000-00000000f00d', '{BEN}', 'Ortiz', 'excused', 'Republican'),
  ('00000000-0000-7000-8000-00000000f00e', '{ANA}', 'Moreno', 'aye', 'Democratic'),
  ('00000000-0000-7000-8000-00000000f00e', null, 'Unlinked', 'aye', 'Democratic'),
  ('00000000-0000-7000-8000-00000000f00e', '{CAL}', 'Reyes', 'nay', 'Democratic');
"""

ROWS_SQL = """
select person_id::text, session_id::text, jurisdiction_id, roll_calls, last_voted_on, aye, nay,
       not_voting, broke
  from ml.member_session_votes
"""

STANDING_SQL = """
select v.id::text, v.session_id::text, s.jurisdiction_id
  from core.votes v join core.sessions s on s.id = v.session_id
 where v.removed_at is null and v.record_kind = 'roll_call'
"""


def _set(conn: Any, sql: str) -> set[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql)
    out = {tuple(r) for r in cur.fetchall()}
    conn.commit()
    return out


def _snapshot(conn: Any) -> tuple[set[tuple[Any, ...]], set[tuple[Any, ...]]]:
    return _set(conn, ROWS_SQL), _set(
        conn,
        "select person_id::text, session_id::text, vote_id::text, jurisdiction_id"
        " from ml.member_party_breaks",
    )


def _single_statement_count(conn: Any) -> None:
    """Main's count: delete each legislature's rows and run SINGLE_SQL once per session."""
    cur = conn.cursor()
    cur.execute("delete from ml.member_party_breaks")
    cur.execute("delete from ml.member_session_votes")
    cur.execute("select id, jurisdiction_id from core.sessions")
    for session, jurisdiction in cur.fetchall():
        cur.execute(SINGLE_SQL, ([str(session)], jurisdiction, jurisdiction))
    conn.commit()


class _Recorder:
    """A connection whose cursors note each COUNT_SQL call's arguments, and can make the n-th
    count of one legislature raise."""

    def __init__(self, conn: Any, fail: tuple[str, int] | None = None) -> None:
        self._conn = conn
        self.counts: list[tuple[str, list[str], list[str]]] = []
        self.statements: list[str] = []
        self._fail = fail

    def cursor(self) -> Any:
        rec = self
        real = self._conn.cursor()

        class _Cur:
            def execute(self, sql: str, args: Any = ()) -> Any:
                rec.statements.append(sql)
                if sql is votes.COUNT_SQL:
                    sessions, ids, jurisdiction = list(args[0]), list(args[1]), args[2]
                    rec.counts.append((jurisdiction, sessions, ids))
                    if rec._fail is not None and rec._fail[0] == jurisdiction:
                        n = sum(1 for c in rec.counts if c[0] == jurisdiction)
                        if n == rec._fail[1]:
                            return real.execute("select 1/0")
                return real.execute(sql, args)

            def __getattr__(self, name: str) -> Any:
                return getattr(real, name)

        return _Cur()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)


@pytest.fixture
def extra(db: str) -> str:  # noqa: F811
    _su(db, EXTRA_SQL)
    return db


@pytest.fixture
def small(monkeypatch: pytest.MonkeyPatch) -> int:
    monkeypatch.setattr(votes, "VOTE_BATCH", 3)
    return 3


def test_batches_equal_the_single_statement_count(
    extra: str,
    ml: Any,  # noqa: F811
    small: int,
) -> None:
    rec = _Recorder(ml)
    result = refresh_votes(rec)
    assert result is not None and set(result.counted) == {WA, US} and result.failed == []
    batched = _snapshot(ml)
    # Each Washington session took more than one batch.
    for session in (S25, S23):
        assert sum(1 for (_, s, _) in rec.counts if s == [session]) > 1
    _single_statement_count(ml)
    assert batched == _snapshot(ml)
    rows, breaks = batched
    stored = {(r[0], r[1]): r[3:] for r in rows}
    # The view the page read before K-192 agrees too.
    live = {}
    cur = ml.cursor()
    cur.execute(LIVE_SQL)
    for r in cur.fetchall():
        live[(r[0], r[1])] = tuple(r[2:])
    ml.commit()
    assert stored == live
    # Ana in 2025-26: f001-f004, f008-f00a: aye 1 (paired), nay 4 (one paired), not voting 2,
    # two breaks (f002 in batch 1, f008 in batch 2).
    assert stored[(ANA, S25)][0] == 7 and stored[(ANA, S25)][2:] == (1, 4, 2, 2)
    assert {b[2] for b in breaks if b[0] == ANA and b[1] == S25} == {
        "00000000-0000-7000-8000-00000000f002",
        "00000000-0000-7000-8000-00000000f008",
    }
    assert stored[(IAN, S25)][2:] == (1, 1, 0, 0)
    assert stored[(BEN, S23)][2:] == (0, 3, 1, 0)
    assert {b[2] for b in breaks if b[0] == CAL} == {"00000000-0000-7000-8000-00000000f00e"}


def test_no_statement_reads_more_than_a_batch(
    extra: str,
    ml: Any,  # noqa: F811
    small: int,
) -> None:
    rec = _Recorder(ml)
    refresh_votes(rec, everything=True)
    standing = _set(ml, STANDING_SQL)
    seen: list[tuple[str, str, str]] = []
    for jurisdiction, sessions, ids in rec.counts:
        assert 0 < len(ids) <= small
        assert len(sessions) == 1
        seen += [(i, sessions[0], jurisdiction) for i in ids]
    # Every standing roll call is counted exactly once.
    assert sorted(seen) == sorted(standing)
    # Only the batched count reads the casts.
    assert [s for s in rec.statements if "vote_casts" in s and s is not votes.COUNT_SQL] == []


def test_a_failed_batch_keeps_the_last_counts(
    extra: str,
    ml: Any,  # noqa: F811
    small: int,
    capsys: pytest.CaptureFixture[str],
) -> None:
    refresh_votes(ml)
    before = _snapshot(ml)
    refreshed = _set(ml, "select jurisdiction_id, refreshed_at from ml.member_vote_refreshes")
    # Washington's second batch raises after its first has written rows.
    rec = _Recorder(ml, fail=(WA, 2))
    capsys.readouterr()
    result = refresh_votes(rec, everything=True)
    assert result is not None and result.failed == [WA] and result.counted == [US]
    after = _snapshot(ml)
    assert {r for r in after[0] if r[2] == WA} == {r for r in before[0] if r[2] == WA}
    assert {r for r in after[1] if r[3] == WA} == {r for r in before[1] if r[3] == WA}
    now = dict(_set(ml, "select jurisdiction_id, refreshed_at from ml.member_vote_refreshes"))
    assert now[WA] == dict(refreshed)[WA]
    assert now[US] > dict(refreshed)[US]
    out = capsys.readouterr().out
    assert f"member votes {US} counted" in out
    assert f"member votes {WA} counted" not in out


def test_logs_each_legislature_counted(
    extra: str,
    ml: Any,  # noqa: F811
    small: int,
    capsys: pytest.CaptureFixture[str],
) -> None:
    refresh_votes(ml)
    lines = [ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("member votes ")]
    wa = [ln for ln in lines if ln.startswith(f"member votes {WA} ")]
    # Washington: 7 + 5 standing roll calls, batches of 3 -> 3 + 2.
    assert len(wa) == 1 and "12 roll calls" in wa[0] and "5 batches" in wa[0]
    assert any(ln.startswith(f"member votes {US} ") for ln in lines)
