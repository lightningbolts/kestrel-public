"""Refresh ml.member_activity, the counts behind the people directory's sorts (K-50).

    python -m kestrel_ml.members

For every person: the seat /people lists (the current one, else the last), the bills they are
prime sponsor of and cosponsor (every session Kestrel holds), the newest day they sponsored a
bill, the newest recorded roll call they voted in, the later of the two, and the first day of
unbroken service in the listed seat's chamber (the tenure sort, K-188). Runs on the worker
server from cron every hour (AGENTS.md rule 24), so /people reads one row per member and counts
nothing on open (rule 25). Connects as kestrel_ml, the only writer of `ml` (rule 2), with
KESTREL_ML_DATABASE_URL. The table is replaced in one transaction, so a reader sees the old rows
or the new ones. A second copy that starts while one runs exits at once.
docs/decisions/0060-people-filters.md

The same run first recounts the voting records of the legislatures whose casts may have changed
(members.votes, K-192, docs/decisions/0279-person-page-reads.md); `--all-votes` recounts all.
The newest vote in the directory comes from those counts, so they run first, and a legislature
whose count fails keeps its last counts without stopping the directory's refresh
(docs/decisions/0372-member-last-vote-from-counts.md).
"""

from __future__ import annotations

import argparse
import sys
from typing import Any

from kestrel_ml.db import connect, ml_url
from kestrel_ml.members.votes import refresh_votes

LOCK_KEY = 0x6B50  # pg advisory lock: one refresh at a time

# The whole hourly job, held from its start to its end (K-708, decision 0689). The two locks
# inside it each cover one step, so two jobs could overlap: a second job that started while the
# first counted votes skipped the count but refreshed the directory alongside it, and one that
# started while the first refreshed the directory counted votes alongside that. A job that finds
# this lock taken exits at once and changes nothing.
JOB_LOCK_KEY = 0x6B5708

REFRESH_SQL = """
with roles as (
  -- Equal starts are peers. Only strictly earlier starts can bridge a gap in service.
  select r.*, max(coalesce(end_date, 'infinity'::date)) over (
    partition by person_id, chamber_id order by start_date
    groups between unbounded preceding and 1 preceding
  ) as previous_end
  from core.person_roles r
),
home as (
  -- The seat the directory lists for each person: the current one, else the one that ended
  -- last. Joint chambers are not seats.
  select distinct on (r.person_id) r.person_id, r.id as role_id, r.end_date is null as current,
         r.chamber_id,
         max(r.start_date) filter (where previous_end is null or previous_end < r.start_date - 7)
           over (partition by r.person_id, r.chamber_id order by r.start_date) as service_since
    from roles r
    join core.chambers c on c.id = r.chamber_id
   where c.kind <> 'joint'
   order by r.person_id, r.end_date desc nulls first, r.start_date desc, r.id desc
),
sp as (
  select sp.person_id, sp.kind, coalesce(sp.added_on, b.introduced_on) as on_day
    from core.bill_sponsors sp
    join core.bills b on b.id = sp.bill_id and b.removed_at is null
   where sp.person_id is not null and sp.removed_on is null
     and sp.kind in ('primary', 'cosponsor')
),
counts as (
  -- The same bills as the bill list's sponsor filter and the member page: standing
  -- sponsorships of bills the source still publishes.
  select person_id,
         count(*) filter (where kind = 'primary')::int as sponsored,
         count(*) filter (where kind = 'cosponsor')::int as cosponsored,
         max(on_day) as last_sponsored_on
    from sp group by person_id
),
voted as (
  -- The newest standing roll call each person has a cast in, from the voting-record counts
  -- (members.votes), which read the same roll calls and are recounted first, per legislature,
  -- only where casts may have changed. Reading core.vote_casts here read all of it (9 GB) every
  -- hour and passed the statement timeout (K-293).
  select person_id, max(last_voted_on) as last_voted_on
    from ml.member_session_votes
   group by person_id
)
insert into ml.member_activity (person_id, listed_role_id, current, sponsored, cosponsored,
                                last_sponsored_on, last_voted_on, last_active_on, service_since,
                                computed_at)
select k.person_id, k.role_id, k.current,
       coalesce(c.sponsored, 0), coalesce(c.cosponsored, 0),
       c.last_sponsored_on, v.last_voted_on, greatest(c.last_sponsored_on, v.last_voted_on),
       k.service_since, now()
  from home k
  left join counts c on c.person_id = k.person_id
  left join voted v on v.person_id = k.person_id
"""


def refresh(conn: Any) -> int | None:
    """Replace every row in one transaction and return how many there are, or None when another
    refresh holds the lock."""
    cur = conn.cursor()
    cur.execute("select pg_try_advisory_xact_lock(%s)", (LOCK_KEY,))
    if not cur.fetchone()[0]:
        conn.rollback()
        return None
    try:
        cur.execute("delete from ml.member_activity")
        cur.execute(REFRESH_SQL)
        cur.execute("select count(*) from ml.member_activity")
        n = int(cur.fetchone()[0])
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return n


def take_job_lock(conn: Any) -> bool:
    """Take the job's session lock (JOB_LOCK_KEY) without waiting. It lasts until the session
    ends, across the job's commits; False when another job holds it."""
    cur = conn.cursor()
    cur.execute("select pg_try_advisory_lock(%s)", (JOB_LOCK_KEY,))
    got = bool(cur.fetchone()[0])
    conn.commit()
    return got


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m kestrel_ml.members")
    parser.add_argument(
        "--all-votes", action="store_true", help="recount every legislature's voting records"
    )
    args = parser.parse_args(argv)
    conn = connect(ml_url())
    try:
        if not take_job_lock(conn):
            print("members: another job is running")
            return 0
        # The voting records first: the directory's newest vote reads them.
        votes = refresh_votes(conn, everything=args.all_votes)
        n = refresh(conn)
    finally:
        conn.close()  # ends the session, and with it the job lock
    print("members: another refresh is running" if n is None else f"members: {n} rows")
    if votes is None:
        print("member votes: another count is running")
    else:
        print(
            f"member votes: counted {len(votes.counted)} legislatures,"
            f" {len(votes.unchanged)} unchanged, {len(votes.failed)} failed"
        )
        if votes.failed:
            print(f"member votes failed: {', '.join(votes.failed)}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
