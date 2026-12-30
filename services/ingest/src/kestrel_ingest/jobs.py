"""The job queue in ingest.jobs (spec section 5, "Job queue").

Workers claim a job with SELECT ... FOR UPDATE SKIP LOCKED, so two workers never take the same
one. A job that raises goes back to pending with exponential backoff (1, 2, 4, ... minutes)
until it has used max_attempts, and then it is 'dead'. A `PermanentJobError` makes it dead at
once, for a job that can never succeed (for example, a media type with no text extractor).

A claim is a lease: `locked_at` plus `LEASE`. If a worker dies after it claims a job, the job
stays 'running' only until the lease runs out; the next claim then takes it again as a new
attempt, or marks it dead when it has used max_attempts. The attempt number fences the old
worker: `complete` and `fail` change the job only while it is still running the same attempt,
so a worker whose lease ran out cannot finish a job that another worker now holds.
"""

from __future__ import annotations

import json
import os
import re
import socket
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

# How long a claimed job may run before another worker may take it. A text fetch or a summary
# takes seconds; a report job well under a minute.
LEASE = timedelta(minutes=30)


class PermanentJobError(Exception):
    pass


@dataclass(frozen=True)
class Job:
    id: int
    kind: str
    payload: dict[str, Any]
    attempts: int  # including this one
    max_attempts: int


def worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


# The next due job of each host whose request slot is free within a second, in claim order
# (decision 0093). Each lateral pick locks one row; the commit after the claim releases the rest.
# A pick never jumps a due job with no host (a requested comparison) of higher priority.
# That check probes jobs_hostless_claim once per kind: the index leads with kind, so the
# summarize and related_bills backlog, which has no host either, is never read (decision 0370).
#
# The hosts come from the pending jobs themselves, by a skip scan of jobs_host_claim (one index
# probe per host), so a host never fetched, which has no ingest.host_pacing row yet, is free too.
# Reading the hosts from host_pacing alone starved those hosts: while any paced host had a job,
# the plain order below never ran, and New York's, Illinois's, and North Carolina's jobs waited
# untouched for days (decision 0221).
_FREE_HOST = (
    "update ingest.jobs set status = 'running', attempts = attempts + 1, locked_by = %s,"
    " locked_at = now()"
    " where id = ("
    "   with recursive hosts(host) as ("
    "     (select host from ingest.jobs where status = 'pending' and host is not null"
    "      order by host limit 1)"
    "     union all"
    "     select (select j.host from ingest.jobs j where j.status = 'pending'"
    "       and j.host is not null and j.host > h.host order by j.host limit 1)"
    "     from hosts h where h.host is not null)"
    "   select j.id from hosts h"
    "   left join ingest.host_pacing p on p.host = h.host"
    "   cross join lateral (select id, priority, run_after from ingest.jobs"
    "     where host = h.host and status = 'pending' and run_after <= now() and kind = any(%s)"
    "       and priority <= %s"
    "     order by priority, run_after, id limit 1 for update skip locked) j"
    "   where h.host is not null"
    "     and (p.next_at is null or p.next_at <= now() + interval '1 second')"
    "     and j.priority <= coalesce((select min(n.priority) from unnest(%s::text[]) k(kind)"
    "       cross join lateral (select priority from ingest.jobs where kind = k.kind"
    "         and host is null and status = 'pending' and run_after <= now()"
    "         order by priority limit 1) n), 32767)"
    "   order by j.priority, j.run_after, j.id limit 1)"
    " returning id, kind, payload, attempts, max_attempts"
)

# The next job in plain claim order: the first of a running job whose lease ran out and the
# first due pending job of each kind. The two sets are picked apart because one condition that
# covers both fits no index, so Postgres sorted every pending job on disk at each claim. Each
# pick reads one index (jobs_running_lease, jobs_kind_claim) and stops at its first row; the
# commit after the claim releases the rows it locked but did not take.
_NEXT = (
    "update ingest.jobs set status = 'running', attempts = attempts + 1, locked_by = %s,"
    " locked_at = now()"
    " where id = ("
    "   with stale as (select id, priority, run_after from ingest.jobs"
    "     where status = 'running' and kind = any(%s) and attempts < max_attempts"
    "       and locked_at < now() - make_interval(secs => %s) and priority <= %s"
    "     order by priority, run_after, id limit 1 for update skip locked),"
    "   due as (select j.id, j.priority, j.run_after from unnest(%s::text[]) k(kind)"
    "     cross join lateral (select id, priority, run_after from ingest.jobs"
    "       where kind = k.kind and status = 'pending' and run_after <= now()"
    "         and priority <= %s"
    "       order by priority, run_after, id limit 1 for update skip locked) j)"
    "   select id from (select * from stale union all select * from due) c"
    "   order by priority, run_after, id limit 1)"
    " returning id, kind, payload, attempts, max_attempts"
)


# The same claim limited to jobs with no host key (decision 0800). The fleet claims by host, so a
# fetch_text job whose version was missing when it was queued has no host and the fleet never sees
# it; the scheduled worker settles these through fetch_text's own checks. jobs_hostless_claim.
_NEXT_HOSTLESS = _NEXT.replace(
    "and attempts < max_attempts", "and attempts < max_attempts and host is null"
).replace(
    "status = 'pending' and run_after <= now()",
    "status = 'pending' and host is null and run_after <= now()",
)
assert _NEXT_HOSTLESS.count("host is null") == 2

LEASE_EXPIRED = "lease expired: the worker stopped without finishing"


def expire_leases(cur: Any, kinds: Iterable[str], lease: timedelta = LEASE) -> dict[str, int]:
    """End the leases that ran out on running jobs of these kinds, inside the caller's
    transaction: a job with attempts left goes back to pending, keeping its place in the claim
    order (run_after is unchanged) and its attempt count, so the next claim takes it as a new
    attempt; a job that has used max_attempts is dead. Returns counts by new status.

    Every claim calls this first, whatever path it takes. Before K-234 an expired lease was
    taken again only by the plain order, which a host-spread claim never reached while any free
    site had a job, and which the text fleet never runs: nine fetch_text jobs stayed 'running'
    for days. The old worker is still fenced: its `complete` and `fail` match only a running
    job at the attempt it claimed."""
    kinds = list(kinds)
    secs = lease.total_seconds()
    cur.execute(
        "update ingest.jobs set status = 'dead', finished_at = now(), locked_by = null,"
        " locked_at = null, last_error = %s"
        " where status = 'running' and locked_at < now() - make_interval(secs => %s)"
        " and attempts >= max_attempts and kind = any(%s)",
        (LEASE_EXPIRED, secs, kinds),
    )
    dead = max(int(cur.rowcount), 0)
    cur.execute(
        "update ingest.jobs set status = 'pending', locked_by = null, locked_at = null,"
        " last_error = %s"
        " where status = 'running' and locked_at < now() - make_interval(secs => %s)"
        " and attempts < max_attempts and kind = any(%s)",
        (LEASE_EXPIRED, secs, kinds),
    )
    pending = max(int(cur.rowcount), 0)
    return {k: n for k, n in (("dead", dead), ("pending", pending)) if n}


def claim(
    conn: Any,
    kinds: Iterable[str],
    locked_by: str,
    *,
    lease: timedelta = LEASE,
    spread_hosts: bool = False,
    max_priority: int = 32767,
    expire: bool = True,
    hostless: bool = False,
) -> Job | None:
    """Take the next due job: a pending one whose run_after has come, or a running one whose
    lease ran out (its worker died). A running job past its lease that has used max_attempts is
    marked dead instead.

    With `spread_hosts` (text fetches, decision 0093), a pending job whose host can be fetched
    within a second comes first, so workers fetch from many sites at once instead of queueing
    behind one site's one request per second. It never comes before a due job with no host and
    a higher priority, such as a comparison a user asked for. A host never fetched before has no
    pacing row and counts as free (decision 0221). Expired leases go back to pending first
    (`expire_leases`), so either order takes them.

    `max_priority` takes only jobs of that priority or a more urgent one (1 is first): the
    readers' text requests run that way, so they never wait behind the backlog (decision 0221).

    `hostless` takes only jobs with no host key (decision 0800)."""
    cur = conn.cursor()
    kinds = list(kinds)
    if expire:
        expire_leases(cur, kinds, lease)
    if spread_hosts and not hostless:
        cur.execute(_FREE_HOST, (locked_by, kinds, max_priority, kinds))
        row = cur.fetchone()
        if row is not None:
            conn.commit()
            payload = row[2] if isinstance(row[2], dict) else json.loads(row[2])
            return Job(int(row[0]), row[1], payload, int(row[3]), int(row[4]))
    cur.execute(
        _NEXT_HOSTLESS if hostless else _NEXT,
        (locked_by, kinds, lease.total_seconds(), max_priority, kinds, max_priority),
    )
    row = cur.fetchone()
    conn.commit()
    if row is None:
        return None
    payload = row[2] if isinstance(row[2], dict) else json.loads(row[2])
    return Job(int(row[0]), row[1], payload, int(row[3]), int(row[4]))


# Matches only the attempt this worker claimed (see the module docstring).
_HELD = " where id = %s and status = 'running' and attempts = %s"


def complete(conn: Any, job: Job) -> str:
    """Mark the job done. Returns 'done', or 'lost' when the lease ran out and the job was
    taken again, in which case nothing changes."""
    held = mark_done(conn, job)
    conn.commit()
    return "done" if held else "lost"


def mark_done(conn: Any, job: Job) -> bool:
    """Stage completion in the caller's transaction. False means the attempt was lost."""
    cur = conn.cursor()
    cur.execute(
        "update ingest.jobs set status = 'done', finished_at = now(), last_error = null" + _HELD,
        (job.id, job.attempts),
    )
    return bool(cur.rowcount == 1)


def fail(conn: Any, job: Job, error: str, *, permanent: bool = False) -> str:
    """Put the job back with backoff, or mark it dead. Returns the new status, or 'lost' when
    the lease ran out and the job was taken again, in which case nothing changes."""
    dead = permanent or job.attempts >= job.max_attempts
    status = "dead" if dead else "pending"
    cur = conn.cursor()
    cur.execute(
        "update ingest.jobs set status = %s, last_error = %s, locked_by = null, locked_at = null,"
        " run_after = now() + make_interval(mins => power(2, %s - 1)::int),"
        " finished_at = case when %s then now() end" + _HELD,
        (status, error[:2000], job.attempts, dead, job.id, job.attempts),
    )
    held = cur.rowcount == 1
    conn.commit()
    return status if held else "lost"


def claim_batch(
    conn: Any,
    kinds: Iterable[str],
    locked_by: str,
    limit: int,
    *,
    lease: timedelta = LEASE,
    expire: bool = True,
    max_priority: int = 32767,
) -> list[Job]:
    """Claim up to `limit` due jobs in one round-trip."""
    if limit <= 0:
        return []
    cur = conn.cursor()
    kind_list = list(kinds)
    if expire:
        expire_leases(cur, kind_list, lease)
    cur.execute(
        "with pick as ("
        "  select id from ingest.jobs"
        "  where kind = any(%s) and status = 'pending' and run_after <= now()"
        "    and priority <= %s"
        "  order by priority, run_after, id"
        "  for update skip locked limit %s"
        ") update ingest.jobs j"
        "  set status = 'running', locked_by = %s, locked_at = now(), attempts = j.attempts + 1"
        "  from pick where j.id = pick.id"
        "  returning j.id, j.kind, j.payload, j.attempts, j.max_attempts",
        (kind_list, max_priority, limit, locked_by),
    )
    rows = cur.fetchall()
    conn.commit()
    out: list[Job] = []
    for row in rows:
        payload = row[2] if isinstance(row[2], dict) else json.loads(row[2])
        out.append(Job(int(row[0]), row[1], payload, int(row[3]), int(row[4])))
    return out


def mark_done_batch(conn: Any, claimed: list[Job]) -> bool:
    """Stage completions without committing. Roll back if any attempt was lost."""
    cur = conn.cursor()
    cur.execute(
        "update ingest.jobs j set status = 'done', finished_at = now(), last_error = null"
        " from unnest(%s::bigint[], %s::int[]) as x(id, attempts)"
        " where j.id = x.id and j.status = 'running' and j.attempts = x.attempts",
        ([j.id for j in claimed], [j.attempts for j in claimed]),
    )
    return bool(cur.rowcount == len(claimed))


def complete_batch(conn: Any, claimed: list[Job]) -> dict[str, int]:
    """Mark a batch of claimed jobs done in one round-trip."""
    if not claimed:
        return {}
    cur = conn.cursor()
    cur.execute(
        "update ingest.jobs j set status = 'done', finished_at = now(), last_error = null"
        " from unnest(%s::bigint[], %s::int[]) as x(id, attempts)"
        " where j.id = x.id and j.status = 'running' and j.attempts = x.attempts",
        ([j.id for j in claimed], [j.attempts for j in claimed]),
    )
    done = max(int(cur.rowcount), 0)
    conn.commit()
    counts: dict[str, int] = {}
    if done:
        counts["done"] = done
    if done < len(claimed):
        counts["lost"] = len(claimed) - done
    return counts


def fail_batch(
    conn: Any, claimed: list[Job], error: str, *, permanent: bool = False
) -> dict[str, int]:
    """Fail a batch of claimed jobs in one round-trip."""
    if not claimed:
        return {}
    cur = conn.cursor()
    ids = [j.id for j in claimed]
    attempts = [j.attempts for j in claimed]
    statuses = [
        "dead" if (permanent or j.attempts >= j.max_attempts) else "pending" for j in claimed
    ]
    cur.execute(
        "update ingest.jobs j set status = x.status, last_error = %s, locked_by = null,"
        " locked_at = null,"
        " run_after = now() + make_interval(mins => power(2, x.attempts - 1)::int),"
        " finished_at = case when x.status = 'dead' then now() end"
        " from unnest(%s::bigint[], %s::int[], %s::text[]) as x(id, attempts, status)"
        " where j.id = x.id and j.status = 'running' and j.attempts = x.attempts"
        " returning j.status",
        (error[:2000], ids, attempts, statuses),
    )
    rows = cur.fetchall()
    conn.commit()
    counts: dict[str, int] = {}
    for (st,) in rows:
        counts[str(st)] = counts.get(str(st), 0) + 1
    if len(rows) < len(claimed):
        counts["lost"] = len(claimed) - len(rows)
    return counts


Handler = Callable[[Job], None]


def poll(
    run: Callable[[], dict[str, int]],
    *,
    duration: float,
    every: float = 1.0,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Run `run` until `duration` seconds have passed: again at once after a pass that did work
    (any nonzero count), and after `every` seconds after an idle one, so a busy queue drains
    without waiting and an idle one costs one query a second (decision 0803)."""
    stop = clock() + duration
    while True:
        counts = run()
        busy = any(counts.values())
        if busy:
            print(" ".join(f"{k}={v}" for k, v in sorted(counts.items())), flush=True)
        remaining = stop - clock()
        if remaining <= 0:
            return
        if not busy:
            sleep(min(every, remaining))


def run_pending(
    conn: Any,
    handlers: dict[str, Handler],
    *,
    locked_by: str | None = None,
    limit: int = 1000,
    lease: timedelta = LEASE,
    spread_hosts: bool = False,
    max_priority: int = 32767,
    stop: Callable[[], bool] | None = None,
    counts: dict[str, int] | None = None,
    hostless: bool = False,
) -> dict[str, int]:
    """Claim and run jobs of the handled kinds until none is due or `limit` have run.
    Returns counts by outcome ('done', 'pending' for a retry, 'dead', and 'lost' for a job
    whose lease ran out before it finished). A kind that runs for hours passes a longer `lease`."""
    who = locked_by or worker_id()
    if counts is None:
        counts = {}
    for idx in range(limit):
        if stop and stop():
            break
        job = claim(
            conn,
            handlers.keys(),
            who,
            lease=lease,
            spread_hosts=spread_hosts,
            max_priority=max_priority,
            expire=(idx == 0),
            hostless=hostless,
        )
        if job is None:
            break
        if stop and stop():
            # The claim itself crossed the deadline. No handler ran, so refund the attempt.
            released = release_many(conn, [job])
            key = "released" if released else "lost"
            counts[key] = counts.get(key, 0) + 1
            break
        try:
            handlers[job.kind](job)
        except PermanentJobError as e:
            conn.rollback()
            outcome = fail(conn, job, f"{type(e).__name__}: {e}", permanent=True)
        except Exception as e:  # one bad job must not stop the worker
            conn.rollback()
            outcome = fail(conn, job, f"{type(e).__name__}: {e}")
        else:
            outcome = complete(conn, job)
        counts[outcome] = counts.get(outcome, 0) + 1
    return counts


# --- Blocks of text jobs per site, for the text fleet (K-193) -------------------------------------
# The fleet (text/fleet.py) claims about a minute of jobs for every site at once and keeps its
# own spacing for each site, so it needs no database connection while it fetches. These calls
# take and settle many jobs in one statement each: from the archbox a round trip is about 56 ms.

# The due fetch_text jobs of up to `hosts` sites, up to a per-site count, in claim order. A site
# qualifies when its pacing slot is free within a second (as in _FREE_HOST), or when the fleet
# already holds it (`own`: it is fetching there and books its own time). Sites in `skip` have
# enough queued. Each job's version comes back with it, so the fetcher needs no other read.
_HOST_BLOCKS = (
    "with recursive hosts(host) as ("
    "  (select host from ingest.jobs where status = 'pending' and host is not null"
    "   order by host limit 1)"
    "  union all"
    "  select (select j.host from ingest.jobs j where j.status = 'pending'"
    "    and j.host is not null and j.host > h.host order by j.host limit 1)"
    "  from hosts h where h.host is not null),"
    " sites as (select h.host from hosts h"
    "  left join ingest.host_pacing p on p.host = h.host"
    "  where h.host is not null and h.host <> all(%(skip)s::text[])"
    # Only a site with a due job counts against the limit: a site whose jobs all wait for a
    # later run_after must not crowd out one with due work (decision 0800).
    "    and exists (select 1 from ingest.jobs d where d.host = h.host and d.status = 'pending'"
    "      and d.kind = 'fetch_text' and d.run_after <= now()"
    "      and d.priority <= %(max_priority)s)"
    "    and (h.host = any(%(own)s::text[])"
    "      or p.next_at is null or p.next_at <= now() + interval '1 second')"
    "  order by h.host = any(%(own)s::text[]) desc, h.host limit %(hosts)s),"
    " picked as (select j.id, j.version_id from sites s cross join lateral ("
    "   select id, case when payload ->> 'version_id'"
    "       ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'"
    "     then (payload ->> 'version_id')::uuid end as version_id"
    "   from ingest.jobs where host = s.host and status = 'pending' and run_after <= now()"
    "     and kind = 'fetch_text' and priority <= %(max_priority)s"
    "   order by priority, run_after, id"
    "   limit coalesce((%(sizes)s::jsonb ->> s.host)::int, %(size)s)"
    "   for update skip locked) j)"
    " update ingest.jobs j set status = 'running', attempts = j.attempts + 1,"
    "  locked_by = %(who)s, locked_at = now()"
    " from picked p left join core.bill_versions v on v.id = p.version_id"
    " where j.id = p.id"
    " returning j.id, j.kind, j.payload, j.attempts, j.max_attempts, j.host,"
    "  v.id is not null, v.bill_id, v.url, v.media_type, v.text_sha256 is not null"
)
# pg8000 takes %s only: the names, in the order they appear, become positional parameters.
_HOST_BLOCK_NAMES = re.findall(r"%\((\w+)\)s", _HOST_BLOCKS)
_HOST_BLOCKS = re.sub(r"%\(\w+\)s", "%s", _HOST_BLOCKS)


@dataclass(frozen=True)
class HostJob:
    """A claimed fetch_text job with its version: `found` is False when the version is gone."""

    job: Job
    host: str
    found: bool
    bill_id: str | None
    url: str | None
    media_type: str | None
    has_text: bool


def claim_host_blocks(
    conn: Any,
    locked_by: str,
    *,
    hosts: int,
    size: int,
    sizes: dict[str, int] | None = None,
    own: Iterable[str] = (),
    skip: Iterable[str] = (),
    max_priority: int = 32767,
) -> list[HostJob]:
    """Claim up to `size` due fetch_text jobs (or `sizes[host]`) for each of up to `hosts` sites,
    in one statement, and commit. The caller books the sites' time with `reserve_hosts` before
    it fetches. A lease that ran out is not taken here: the job worker's plain claim takes it."""
    cur = conn.cursor()
    named = {
        "skip": sorted(skip),
        "own": sorted(own),
        "hosts": hosts,
        "max_priority": max_priority,
        "sizes": json.dumps(sizes or {}),
        "size": size,
        "who": locked_by,
    }
    # Both scans walk jobs_host_claim, so the claim is short; the limit keeps it well under
    # the pool's two-minute statement timeout whatever the queue holds.
    cur.execute("set local statement_timeout = '30s'")
    cur.execute(_HOST_BLOCKS, tuple(named[n] for n in _HOST_BLOCK_NAMES))
    rows = cur.fetchall()
    conn.commit()
    out = []
    for r in rows:
        payload = r[2] if isinstance(r[2], dict) else json.loads(r[2])
        job = Job(int(r[0]), r[1], payload, int(r[3]), int(r[4]))
        bill = None if r[7] is None else str(r[7])
        out.append(HostJob(job, r[5], bool(r[6]), bill, r[8], r[9], bool(r[10])))
    return out


def reserve_hosts(conn: Any, seconds: dict[str, float]) -> dict[str, float]:
    """Book `seconds[host]` of each host's request time in ingest.host_pacing, after any time
    another worker booked, and commit. Returns, per host, how many seconds from now the booked
    time starts (0 when it starts now). Every worker reads the same rows (decision 0079), so no
    other process fetches from a host during time the fleet booked."""
    if not seconds:
        return {}
    hosts = sorted(seconds)
    cur = conn.cursor()
    cur.execute(
        "insert into ingest.host_pacing (host, next_at)"
        " select h, clock_timestamp() from unnest(%s::text[]) h on conflict do nothing",
        (hosts,),
    )
    cur.execute(
        "update ingest.host_pacing p"
        " set next_at = greatest(p.next_at, clock_timestamp()) + make_interval(secs => x.s)"
        " from unnest(%s::text[], %s::float8[]) x(host, s) where p.host = x.host"
        " returning p.host, greatest(0, extract(epoch from (p.next_at - clock_timestamp()))"
        "   - x.s)::float8",
        (hosts, [float(seconds[h]) for h in hosts]),
    )
    out = {str(h): float(w) for h, w in cur.fetchall()}
    conn.commit()
    return out


def renew_leases(conn: Any, locked_by: str, jobs: Iterable[Job], older_than: float) -> int:
    """Start the lease again on each of these jobs that `locked_by` still holds at the attempt
    it claimed, when its lease began more than `older_than` seconds ago, and commit. Returns how
    many were renewed. For the text fleet, whose fetched texts can wait for a writer longer than
    a lease (decision 0313): a live holder keeps its jobs, and a holder that dies stops renewing,
    so its leases run out as before. A job another worker took is never touched."""
    jobs = list(jobs)
    if not jobs:
        return 0
    cur = conn.cursor()
    cur.execute(
        "update ingest.jobs j set locked_at = now()"
        " from unnest(%s::bigint[], %s::smallint[]) x(id, att)"
        " where j.id = x.id and j.status = 'running' and j.attempts = x.att"
        " and j.locked_by = %s and j.locked_at < now() - make_interval(secs => %s)",
        ([j.id for j in jobs], [j.attempts for j in jobs], locked_by, float(older_than)),
    )
    n = max(int(cur.rowcount), 0)
    conn.commit()
    return n


def complete_many(conn: Any, jobs: Iterable[Job]) -> int:
    """Mark these jobs done in one statement (only the attempt each worker holds) and commit.
    Returns how many were still held."""
    jobs = list(jobs)
    if not jobs:
        return 0
    cur = conn.cursor()
    cur.execute(
        "update ingest.jobs j set status = 'done', finished_at = now(), last_error = null"
        " from unnest(%s::bigint[], %s::smallint[]) x(id, att)"
        " where j.id = x.id and j.status = 'running' and j.attempts = x.att",
        ([j.id for j in jobs], [j.attempts for j in jobs]),
    )
    n = max(int(cur.rowcount), 0)
    conn.commit()
    return n


def fail_many(conn: Any, failures: Iterable[tuple[Job, str, bool]]) -> dict[str, int]:
    """`fail` for many jobs in one statement: each (job, error, permanent) goes back with
    backoff, or is dead. Commits, and returns counts by new status."""
    rows = list(failures)
    if not rows:
        return {}
    cur = conn.cursor()
    cur.execute(
        "update ingest.jobs j set"
        " status = case when x.perm or j.attempts >= j.max_attempts then 'dead' else 'pending' end,"
        " last_error = x.err, locked_by = null, locked_at = null,"
        " run_after = now() + make_interval(mins => power(2, j.attempts - 1)::int),"
        " finished_at = case when x.perm or j.attempts >= j.max_attempts then now() end"
        " from unnest(%s::bigint[], %s::smallint[], %s::text[], %s::bool[]) x(id, att, err, perm)"
        " where j.id = x.id and j.status = 'running' and j.attempts = x.att"
        " returning j.status",
        (
            [j.id for j, _, _ in rows],
            [j.attempts for j, _, _ in rows],
            [e[:2000] for _, e, _ in rows],
            [p for _, _, p in rows],
        ),
    )
    counts: dict[str, int] = {}
    for (status,) in cur.fetchall():
        counts[status] = counts.get(status, 0) + 1
    conn.commit()
    return counts


# The version by its key, not its id cast to text, which read all of core.bill_versions on every
# call (K-300, decision 0375).
REQUEUE_MOVED = (
    "update ingest.jobs j set status = 'pending', attempts = j.attempts - 1,"
    " locked_by = null, locked_at = null, run_after = now(), host = ingest.url_host(v.url)"
    " from unnest(%s::bigint[], %s::smallint[], %s::text[]) x(id, att, url),"
    " core.bill_versions v"
    " where j.id = x.id and j.status = 'running' and j.attempts = x.att"
    "   and v.id = (j.payload ->> 'version_id')::uuid"
    "   and v.url is not null and v.url is distinct from x.url"
    " returning j.id"
)


def requeue_moved(conn: Any, fetched_from: Iterable[tuple[Job, str]]) -> set[int]:
    """Of these claimed fetch_text jobs, each with the URL its attempt used, put back pending
    (the attempt not counted) every one whose version now has another URL, with its host taken
    from the new URL. Commits, and returns the ids put back; the rest are left to fail."""
    rows = list(fetched_from)
    if not rows:
        return set()
    cur = conn.cursor()
    cur.execute(
        REQUEUE_MOVED,
        ([j.id for j, _ in rows], [j.attempts for j, _ in rows], [u for _, u in rows]),
    )
    moved = {int(r[0]) for r in cur.fetchall()}
    conn.commit()
    return moved


def release_many(conn: Any, jobs: Iterable[Job]) -> int:
    """Put claimed jobs that never ran back as they were: pending, this attempt not counted.
    For a fleet that stops with jobs still queued. Commits, and returns how many."""
    jobs = list(jobs)
    if not jobs:
        return 0
    cur = conn.cursor()
    cur.execute(
        "update ingest.jobs j set status = 'pending', attempts = j.attempts - 1,"
        " locked_by = null, locked_at = null"
        " from unnest(%s::bigint[], %s::smallint[]) x(id, att)"
        " where j.id = x.id and j.status = 'running' and j.attempts = x.att",
        ([j.id for j in jobs], [j.attempts for j in jobs]),
    )
    n = max(int(cur.rowcount), 0)
    conn.commit()
    return n


def pause_host(conn: Any, url: str, minutes: int, note: str) -> int:
    """Hold every pending fetch_text job from the site of `url` for `minutes`, with `note` as
    its last error: the site did not answer a fetch (decision 0293), so the others would only
    wait out their own timeouts. Commits, and returns how many jobs it held."""
    if not url:
        return 0
    cur = conn.cursor()
    cur.execute(
        "update ingest.jobs set run_after = greatest(run_after, now() + make_interval(mins => %s)),"
        " last_error = %s"
        " where kind = 'fetch_text' and status = 'pending' and host = ingest.url_host(%s)",
        (minutes, note[:2000], url),
    )
    n = max(int(cur.rowcount), 0)
    conn.commit()
    return n
