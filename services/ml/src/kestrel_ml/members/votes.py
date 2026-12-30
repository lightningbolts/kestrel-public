"""Recount each person's voting record into ml.member_session_votes and ml.member_party_breaks
(K-192, docs/decisions/0279-person-page-reads.md).

The person page's voting record (decision 0039) shows each session's roll calls, aye, nay, not
voting, and party breaks. Counting them on open read core.vote_cast_flags, which works out a
party majority for every cast, and took seconds for a heavy voter on a cold cache. This job
writes the same counts, one row per person and session, and the roll calls behind each party
break, so the page reads a few rows (AGENTS.md rule 25).

The same pass writes each member's party unity per session and chamber into
ml.member_party_unity, by the rules of the core.party_unity view, for the workspace vote and
chamber pages: that view works out a party majority for every cast of the session, and timed out
on a U.S. House roll call (K-462, docs/decisions/0515-precomputed-party-unity.md).

Last, it recounts who votes like whom (members/pairs.py, K-958, decision 0860).

Decision 0809: daily sweeps cover active and recently ended sessions. A staggered weekly
sweep, first count, --all-votes or completed backfill/replay includes history.
Each count is staged in temporary tables, and only the rows that differ are written:
the full delete and rewrite deleted 27 million party-break rows in 2,360 counts. Each legislature
is counted in its own transaction, so a reader sees the old rows or the new ones.
"""

from __future__ import annotations

import sys
import time
import traceback
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from kestrel_ml.changes import (
    QUIET_ADAPTERS,
    SCOPED_RUNS_SQL,
    ChangeLog,
    Run,
    event_sessions,
    load_change_log,
)
from kestrel_ml.dashboards.sessions import session_start
from kestrel_ml.members.pairs import refresh_pairs

# The voting-record count, apart from ml.member_activity's lock (members.refresh.LOCK_KEY).
VOTES_LOCK_KEY = 0x6B5192

# The most roll calls one count statement reads (decision 0378). On a loaded production disk the
# casts of 300 New York roll calls read 1,072 blocks of vote_casts_vote at about 18 ms a block:
# about 19 s, so 1,000 roll calls read some 3,600 blocks in about 65 s, half the 2-minute
# statement timeout, while New York's 15,493 roll calls of 2025-26 in one statement would take
# some 17 minutes. Each batch is its own statement and its own timeout.
VOTE_BATCH = 1000

# One batch of a session's roll calls, by keyset paging on id. The session's standing roll calls
# are read whole from votes_session_roll_calls first (15,493 index entries for New York's
# largest), so the limit cannot lead the planner to walk core.votes in id order instead.
BATCH_SQL = """
with s as materialized (
  select id from core.votes
   where session_id = %s and removed_at is null and record_kind = 'roll_call'
)
select id from s where id > %s::uuid order by id limit %s
"""

# The count's staging tables, one transaction long (decision 0689): the batches add into them,
# and SYNC_SQL writes only the rows that differ from the stored ones.
STAGE_SQL = """
create temp table if not exists mv_breaks (
  person_id uuid not null, session_id uuid not null, vote_id uuid not null,
  jurisdiction_id text not null, voted_on date not null, voted_at timestamptz, day_seq integer,
  on_bill boolean not null,
  primary key (person_id, session_id, vote_id)
) on commit drop;
create temp table if not exists mv_session_votes (
  person_id uuid not null, session_id uuid not null, jurisdiction_id text not null,
  roll_calls integer not null, last_voted_on date not null, aye integer not null,
  nay integer not null, not_voting integer not null, broke integer not null,
  primary key (person_id, session_id)
) on commit drop;
create temp table if not exists mv_unity (
  person_id uuid not null, session_id uuid not null, chamber_id text not null,
  jurisdiction_id text not null, with_party integer not null, eligible integer not null,
  broke_with_party integer not null,
  primary key (person_id, session_id, chamber_id)
) on commit drop;
truncate mv_breaks, mv_session_votes, mv_unity
"""

# One batch of standing roll calls and their casts. The party majority, the party break, and
# party unity are the rules of core.vote_cast_flags and core.party_unity: a party's majority on a
# roll call is the position (aye or nay, exactly) more of its members took, independents and
# nonpartisans have none, and a member breaks when they voted aye or nay against it. A member's
# unity counts the roll calls where they voted aye or nay and their party had a majority, per
# session and chamber; batches add into the row, and the table works out the ratio. The record's
# sides count paired votes with their side and every other position as not voting
# (lib/data/voteRecord.ts). The batch adds into the staging tables (STAGE_SQL).
COUNT_SQL = """
with x as materialized (
  select v.session_id, v.chamber_id, v.voted_on, v.voted_at, v.day_seq,
         v.bill_id is not null as on_bill, c.vote_id, c.person_id, c.position, c.party_at_vote
    from core.votes v
    join core.vote_casts c on c.vote_id = v.id
   where v.session_id = any(%s::uuid[]) and v.id = any(%s::uuid[])
     and v.removed_at is null and v.record_kind = 'roll_call'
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
  select x.person_id, x.session_id, x.chamber_id, x.voted_on, x.voted_at, x.day_seq, x.on_bill,
         x.vote_id, x.position,
         (x.position in ('aye', 'nay') and m.majority is not null) as eligible,
         (x.position in ('aye', 'nay') and m.majority is not null
          and x.position = m.majority) as with_party,
         (x.position in ('aye', 'nay') and m.majority is not null
          and x.position <> m.majority) as broke
    from x
    left join majority m on m.vote_id = x.vote_id and m.party_at_vote = x.party_at_vote
   where x.person_id is not null
),
breaks as (
  insert into mv_breaks (person_id, session_id, vote_id, jurisdiction_id, voted_on, voted_at,
                         day_seq, on_bill)
  select f.person_id, f.session_id, f.vote_id, %s, f.voted_on, f.voted_at, f.day_seq, f.on_bill
    from flagged f where f.broke
),
unity as (
  insert into mv_unity (person_id, session_id, chamber_id, jurisdiction_id, with_party, eligible,
                        broke_with_party)
  select f.person_id, f.session_id, f.chamber_id, %s,
         count(*) filter (where f.with_party)::int, count(*)::int,
         count(*) filter (where f.broke)::int
    from flagged f
   where f.eligible
   group by f.person_id, f.session_id, f.chamber_id
  on conflict (person_id, session_id, chamber_id) do update
     set with_party = mv_unity.with_party + excluded.with_party,
         eligible = mv_unity.eligible + excluded.eligible,
         broke_with_party = mv_unity.broke_with_party + excluded.broke_with_party
)
insert into mv_session_votes (person_id, session_id, jurisdiction_id, roll_calls, last_voted_on,
                              aye, nay, not_voting, broke)
select f.person_id, f.session_id, %s, count(*)::int, max(f.voted_on),
       count(*) filter (where f.position in ('aye', 'paired_aye'))::int,
       count(*) filter (where f.position in ('nay', 'paired_nay'))::int,
       count(*) filter (where f.position not in ('aye', 'paired_aye', 'nay', 'paired_nay'))::int,
       count(*) filter (where f.broke)::int
  from flagged f
 group by f.person_id, f.session_id
on conflict (person_id, session_id) do update
   set roll_calls = mv_session_votes.roll_calls + excluded.roll_calls,
       last_voted_on = greatest(mv_session_votes.last_voted_on, excluded.last_voted_on),
       aye = mv_session_votes.aye + excluded.aye,
       nay = mv_session_votes.nay + excluded.nay,
       not_voting = mv_session_votes.not_voting + excluded.not_voting,
       broke = mv_session_votes.broke + excluded.broke
"""

# Write the staged counts of the counted sessions (a legislature and its session ids, given once
# for each table) over the stored ones: delete the
# stored rows the count no longer has, insert the new ones, and update only the rows whose counts
# changed. A row that did not change is not written, and keeps its computed_at (decision 0689).
SYNC_SQL = """
with gone_breaks as (
  delete from ml.member_party_breaks m
   where m.jurisdiction_id = %s and m.session_id = any(%s::uuid[])
     and not exists (select from mv_breaks x where x.person_id = m.person_id
                      and x.session_id = m.session_id and x.vote_id = m.vote_id)
  returning 1
),
new_breaks as (
  insert into ml.member_party_breaks (person_id, session_id, vote_id, jurisdiction_id)
  select x.person_id, x.session_id, x.vote_id, x.jurisdiction_id from mv_breaks x
  on conflict (person_id, session_id, vote_id) do update
     set jurisdiction_id = excluded.jurisdiction_id
   where ml.member_party_breaks.jurisdiction_id is distinct from excluded.jurisdiction_id
  returning 1
),
gone_votes as (
  delete from ml.member_session_votes m
   where m.jurisdiction_id = %s and m.session_id = any(%s::uuid[])
     and not exists (select from mv_session_votes x
                      where x.person_id = m.person_id and x.session_id = m.session_id)
  returning 1
),
new_votes as (
  insert into ml.member_session_votes (person_id, session_id, jurisdiction_id, roll_calls,
                                       last_voted_on, aye, nay, not_voting, broke, computed_at)
  select x.person_id, x.session_id, x.jurisdiction_id, x.roll_calls, x.last_voted_on, x.aye, x.nay,
         x.not_voting, x.broke, now()
    from mv_session_votes x
  on conflict (person_id, session_id) do update
     set jurisdiction_id = excluded.jurisdiction_id, roll_calls = excluded.roll_calls,
         last_voted_on = excluded.last_voted_on, aye = excluded.aye, nay = excluded.nay,
         not_voting = excluded.not_voting, broke = excluded.broke,
         computed_at = excluded.computed_at
   where (ml.member_session_votes.jurisdiction_id, ml.member_session_votes.roll_calls,
          ml.member_session_votes.last_voted_on, ml.member_session_votes.aye,
          ml.member_session_votes.nay, ml.member_session_votes.not_voting,
          ml.member_session_votes.broke)
         is distinct from
         (excluded.jurisdiction_id, excluded.roll_calls, excluded.last_voted_on, excluded.aye,
          excluded.nay, excluded.not_voting, excluded.broke)
  returning 1
),
gone_unity as (
  delete from ml.member_party_unity m
   where m.jurisdiction_id = %s and m.session_id = any(%s::uuid[])
     and not exists (select from mv_unity x where x.person_id = m.person_id
                      and x.session_id = m.session_id and x.chamber_id = m.chamber_id)
  returning 1
),
new_unity as (
  insert into ml.member_party_unity (person_id, session_id, chamber_id, jurisdiction_id,
                                     with_party, eligible, broke_with_party)
  select x.person_id, x.session_id, x.chamber_id, x.jurisdiction_id, x.with_party, x.eligible,
         x.broke_with_party
    from mv_unity x
  on conflict (person_id, session_id, chamber_id) do update
     set jurisdiction_id = excluded.jurisdiction_id, with_party = excluded.with_party,
         eligible = excluded.eligible, broke_with_party = excluded.broke_with_party
   where (ml.member_party_unity.jurisdiction_id, ml.member_party_unity.with_party,
          ml.member_party_unity.eligible, ml.member_party_unity.broke_with_party)
         is distinct from
         (excluded.jurisdiction_id, excluded.with_party, excluded.eligible,
          excluded.broke_with_party)
  returning 1
)
select (select count(*) from gone_breaks) + (select count(*) from new_breaks)
       + (select count(*) from gone_votes) + (select count(*) from new_votes)
       + (select count(*) from gone_unity) + (select count(*) from new_unity)
"""

# How many of a member's newest breaks on bills are kept for each session (K-958): as many as the
# connections explorer draws (VOTE_QUOTAS.breaksByMember in lib/data/connectionVotes.ts).
NEWEST_BREAKS = 8

# The newest breaks of the counted sessions, from the staged ones, over the stored ones. A new
# break is one row in and at most one out; nothing else is written.
NEWEST_SQL = """
with x as materialized (
  select person_id, session_id, voted_on, vote_id, jurisdiction_id
    from (select b.*, row_number() over (
                   partition by person_id, session_id
                   order by voted_on desc, voted_at desc nulls last, day_seq desc nulls last,
                            vote_id desc) as nth
            from mv_breaks b where on_bill) r
   where nth <= %s
),
gone as (
  delete from ml.member_newest_breaks m
   where m.jurisdiction_id = %s and m.session_id = any(%s::uuid[])
     and not exists (select from x where x.person_id = m.person_id and x.session_id = m.session_id
                        and x.voted_on = m.voted_on and x.vote_id = m.vote_id)
  returning 1
),
fresh as (
  insert into ml.member_newest_breaks (person_id, session_id, voted_on, vote_id, jurisdiction_id)
  select person_id, session_id, voted_on, vote_id, jurisdiction_id from x
  on conflict (person_id, session_id, voted_on, vote_id) do update
     set jurisdiction_id = excluded.jurisdiction_id
   where ml.member_newest_breaks.jurisdiction_id is distinct from excluded.jurisdiction_id
  returning 1
)
select (select count(*) from gone) + (select count(*) from fresh)
"""

# Zero, the keyset start: below every uuid.
FIRST_ID = "00000000-0000-0000-0000-000000000000"


@dataclass
class VoteResult:
    counted: list[str] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)
    # Legislatures whose count raised (a statement timeout, say). Each keeps its last counts and
    # backs off failed history counts; the legislatures after it still count (K-293).
    failed: list[str] = field(default_factory=list)


def _rotation_due(slot: int, weekday: int) -> bool:
    return slot % 7 == weekday


def sessions_to_count(conn: Any, log: ChangeLog, jurisdiction_id: str) -> set[str] | None:
    """None means all history. Distribute legislatures evenly across UTC weekdays."""
    cur = conn.cursor()
    cur.execute(
        """
        select refreshed_at, least(refreshed_at, full_at) < now() - interval '1 day'
               or full_at is null,
               history_at is null or history_at < date_trunc('day', now(), 'UTC'),
               (select count(*) from core.jurisdictions where id < j.id),
               extract(dow from now() at time zone 'UTC')::int,
               t.retry_at > now()
          from core.jurisdictions j
          left join ml.member_vote_refreshes r on r.jurisdiction_id = j.id
          left join ml.vote_history_retries t on t.jurisdiction_id = j.id
         where j.id = %s
        """,
        (jurisdiction_id,),
    )
    since, daily, eligible, slot, weekday, delayed = cur.fetchone()
    # A pending retry survives partial sweeps, even if they advance past a replay.
    if delayed is False:
        return None
    if not delayed and (since is None or (eligible and _rotation_due(slot, weekday))):
        return None
    runs = []
    if since is None:
        daily = True
    else:
        if since < log.floor:
            daily = True
            cur.execute(SCOPED_RUNS_SQL, ([jurisdiction_id], list(QUIET_ADAPTERS), since, since))
            runs = [Run(*row) for row in cur.fetchall()]
        else:
            runs = log.triggers([jurisdiction_id], since)
        if any(r.kind != "live" for r in runs):
            if not delayed:
                return None
            daily = True
    if not daily and not runs:
        return set()
    # Use the legislature's clock. A newer regular session closes the gap left by
    # missing end dates in archive imports, even for old special sessions.
    cur.execute(
        f"""
        with sessions as (
          select s.*, (now() at time zone j.timezone)::date as today,
                 {session_start("s")} as sort_date
            from core.sessions s join core.jurisdictions j on j.id = s.jurisdiction_id
           where j.id = %s
        ), newest as (
          select id, sort_date from sessions
           where parent_id is null and kind in ('biennium', 'congress', 'regular')
             and sort_date <= today
           order by sort_date desc, identifier desc limit 1
        )
        select s.id::text from sessions s left join newest n on true
         where s.id = n.id or (s.parent_id = n.id and s.sort_date <= s.today)
            or (s.start_date <= s.today and
                (s.end_date >= s.today - 30 or
                 (s.end_date is null and (n.sort_date is null or s.start_date >= n.sort_date))))
        """,
        (jurisdiction_id,),
    )
    recent = {s for (s,) in cur.fetchall()}
    # Changed sessions are counted whatever their age, as before decision 0809: only the sweep of
    # unchanged history moved to the weekly rotation.
    changed = event_sessions(conn, runs, jurisdiction_id) if runs else set()
    return (recent | changed) if daily else changed


def needs_count(conn: Any, jurisdiction_id: str, log: ChangeLog | None = None) -> bool:
    """Whether a legislature's counts may be out of date (`sessions_to_count` is not empty)."""
    log = log or load_change_log(conn, "ml.member_vote_refreshes")
    return sessions_to_count(conn, log, jurisdiction_id) != set()


def count_jurisdiction(
    conn: Any,
    jurisdiction_id: str,
    only: Collection[str] | None = None,
    *,
    loaded_at: datetime | None = None,
) -> tuple[int, int]:
    """Recount one legislature's sessions (every one, or those in `only`), write the rows that
    changed,
    and record when the count began (now() is the start of the transaction, before the count read
    anything), and for a count of every session, that it was full. The caller commits.

    The roll calls are found by session (votes_session_roll_calls) and their casts by vote
    (vote_casts_vote). A legislature holds a few percent of the casts, but the planner can guess
    more and read all of core.vote_casts (7.9 GB on production, 24 s for Tennessee), so the count
    discourages sequential scans throughout the count, including the final sync.

    Each session is counted in batches of at most VOTE_BATCH roll calls, one statement each
    (decisions 0373 and 0378): a party majority is per roll call and a roll call is in one
    session, so a batch of whole roll calls gives exact breaks, and each batch adds its counts
    into the person's session row. The statement timeout applies to one batch's casts; New York's
    and Virginia's sessions, counted whole, passed it. Returns the roll calls and batches."""
    cur = conn.cursor()
    cur.execute("set local enable_seqscan = off")
    cur.execute("select id from core.sessions where jurisdiction_id = %s", (jurisdiction_id,))
    every = [str(s) for (s,) in cur.fetchall()]
    wanted = None if only is None else set(only)
    sessions = every if wanted is None else [s for s in every if s in wanted]
    cur.execute(STAGE_SQL)
    roll_calls = batches = 0
    for session in sessions:
        last = FIRST_ID
        while True:
            cur.execute(BATCH_SQL, (session, last, VOTE_BATCH))
            ids = [str(v) for (v,) in cur.fetchall()]
            if not ids:
                break
            cur.execute(
                COUNT_SQL, ([session], ids, jurisdiction_id, jurisdiction_id, jurisdiction_id)
            )
            roll_calls += len(ids)
            batches += 1
            if len(ids) < VOTE_BATCH:
                break
            last = ids[-1]
    # A full count also clears rows of sessions the legislature no longer has.
    counted = sessions
    if wanted is None:
        cur.execute(
            "select distinct session_id::text from ml.member_session_votes"
            " where jurisdiction_id = %s"
            " union select distinct session_id::text from ml.member_party_breaks"
            " where jurisdiction_id = %s"
            " union select distinct session_id::text from ml.member_party_unity"
            " where jurisdiction_id = %s",
            (jurisdiction_id,) * 3,
        )
        counted = sorted(set(every) | {s for (s,) in cur.fetchall()})
    cur.execute(SYNC_SQL, (jurisdiction_id, counted) * 3)
    cur.execute(NEWEST_SQL, (NEWEST_BREAKS, jurisdiction_id, counted))
    # Who votes like whom, from the same change signal and in the same transaction (K-958).
    refresh_pairs(conn, jurisdiction_id, sessions)
    cur.execute(
        """
        insert into ml.member_vote_refreshes as r
          (jurisdiction_id, refreshed_at, full_at, history_at)
        values (%s, coalesce(%s::timestamptz, now()), now(), case when %s then now() end)
        on conflict (jurisdiction_id) do update set refreshed_at = excluded.refreshed_at,
          full_at = case when excluded.history_at is not null or r.full_at is null
                         or least(r.refreshed_at, r.full_at) < now() - interval '1 day'
                         then now() else r.full_at end,
          history_at = coalesce(excluded.history_at, r.history_at)
        """,
        (jurisdiction_id, loaded_at, wanted is None),
    )
    cur.execute("reset enable_seqscan")
    return roll_calls, batches


def refresh_votes(conn: Any, everything: bool = False) -> VoteResult | None:
    """Recount every legislature whose casts may have changed, or every one with `everything`.
    None when another count holds the lock."""
    cur = conn.cursor()
    cur.execute("select pg_try_advisory_lock(%s)", (VOTES_LOCK_KEY,))
    got = bool(cur.fetchone()[0])
    conn.commit()
    if not got:
        return None
    result = VoteResult()
    try:
        cur.execute("select id from core.jurisdictions order by id")
        jurisdictions = [j for (j,) in cur.fetchall()]
        # The runs since the oldest count, read once for every legislature (decision 0689).
        # A partial count must not advance past a replay that finished during earlier counts.
        cur.execute("select now()")
        loaded_at = cur.fetchone()[0]
        log = load_change_log(conn, "ml.member_vote_refreshes")
        conn.commit()
        for j in jurisdictions:
            started = time.monotonic()
            history = False
            try:
                only = None if everything else sessions_to_count(conn, log, j)
                if only == set():
                    conn.rollback()
                    result.unchanged.append(j)
                    continue
                # Two arguments for a full count, as before the sessions were chosen.
                if only is None:
                    history = True
                    counted = count_jurisdiction(conn, j)
                    cur.execute(
                        "delete from ml.vote_history_retries where jurisdiction_id = %s", (j,)
                    )
                else:
                    counted = count_jurisdiction(conn, j, only, loaded_at=loaded_at)
                conn.commit()
            except Exception:
                conn.rollback()
                print(f"member votes {j} failed:", file=sys.stderr)
                traceback.print_exc()
                if history:
                    cur.execute(
                        """
                        insert into ml.vote_history_retries as r (jurisdiction_id, retry_at)
                        values (%s, now() + interval '6 hours')
                        on conflict (jurisdiction_id) do update set
                          attempts = r.attempts + 1,
                          retry_at = now() + case r.attempts
                            when 1 then interval '12 hours'
                            when 2 then interval '24 hours'
                            else interval '7 days' end
                        """,
                        (j,),
                    )
                    conn.commit()
                result.failed.append(j)
                continue
            result.counted.append(j)
            # One line per legislature, so a later failure shows how far the run got.
            roll_calls, batches = counted if counted else (0, 0)
            scope = "every session" if only is None else f"{len(only)} selected sessions"
            print(
                f"member votes {j} counted: {roll_calls} roll calls, {batches} batches,"
                f" {scope}, {time.monotonic() - started:.1f} s",
                flush=True,
            )
        # A legislature that is gone leaves no rows behind.
        for table in (
            "member_party_breaks",
            "member_session_votes",
            "member_party_unity",
            "member_vote_pairs",
            "member_pair_rosters",
            "member_newest_breaks",
            "member_vote_refreshes",
            "vote_history_retries",
        ):
            cur.execute(
                f"delete from ml.{table} where not (jurisdiction_id = any(%s::text[]))",
                (jurisdictions,),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.execute("select pg_advisory_unlock(%s)", (VOTES_LOCK_KEY,))
        conn.commit()
    return result
