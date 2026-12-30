"""Whether anything a precomputed count reads may have changed since it was counted (decision
0373, which narrows decision 0146; read once per job since decision 0689).

A live run changes what a dashboard or a voting record shows only when it records an event: a new
action, vote, or version goes through `core.record_event()` (rule 26). Live runs poll every few
minutes and most find nothing new, so recounting a legislature after every live run recounted
nearly every legislature every hour, and the heaviest counts passed the statement timeout. A
backfill or replay writes no events (rule 5), so it counts once it ends. What changes without
either (a live run that rewrites a bill's title, with no new action, say) waits for the next
local day, when every count runs again.

Each job asked that once per scope, and each ask scanned ingest.runs: 49,271 asks, 71,208 s and
8.2 M pages read since 2026-11-28 (decision 0689). A job now reads the runs once, when it starts
(`ChangeLog.load`), through the runs_finished index, and answers each scope from that list.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

# Multi-jurisdiction adapters whose writes no count reads: bill-text writes texts, summaries,
# diffs and related bills.
QUIET_ADAPTERS = ("bill-text",)

# Probe bill_events_run once for all candidate live IDs. Multiple events still qualify a run once.
_EVENT_RUNS = """
event_runs as (
  select distinct e.run_id from core.bill_events e
   where e.run_id = any(array(select id from cand where kind = 'live'))
)
"""
_HAS_CHANGE = "kind <> 'live' or id in (select run_id from event_runs)"

_SCOPED_RUNS = f"""
with cand as materialized (
  select r.id, r.jurisdiction_id, r.kind, r.status, r.finished_at from ingest.runs r
   where (r.jurisdiction_id = any(%s::text[])
          or (r.jurisdiction_id is null and not (r.adapter = any(%s::text[]))))
     and ((r.kind <> 'live' and r.finished_at >= %s)
          or (r.kind = 'live' and (r.status = 'running' or r.finished_at >= %s)))
), {_EVENT_RUNS}
"""
CHANGED_SQL = f"{_SCOPED_RUNS}select exists (select from cand where {_HAS_CHANGE})"
SCOPED_RUNS_SQL = f"{_SCOPED_RUNS}select * from cand where {_HAS_CHANGE}"

# Every run that may have changed a count since `floor`, by the rule of CHANGED_SQL, in one read:
# backfills and replays that finished since, and live runs that finished since or are still going
# and recorded an event. `finished_at is null` is the running runs, read through the same index
# as the finished ones (runs_finished). A live run's events are found by run, as in CHANGED_SQL.
RUNS_SQL = f"""
with cand as materialized (
  select r.id, r.jurisdiction_id, r.kind, r.status, r.finished_at
    from ingest.runs r
   where (r.finished_at >= %s or r.finished_at is null)
     and (r.jurisdiction_id is not null or not (r.adapter = any(%s::text[])))
     and ((r.kind <> 'live' and r.finished_at >= %s)
          or (r.kind = 'live' and (r.status = 'running' or r.finished_at >= %s)))
), {_EVENT_RUNS}
select * from cand where {_HAS_CHANGE}
"""


def changed_since(conn: Any, jurisdictions: Sequence[str], since: datetime) -> bool:
    """True when a backfill or replay for one of `jurisdictions` (or for every jurisdiction)
    finished at or after `since`, or a live run that ended then or is still going recorded an
    event. A live run's events carry its transaction's start as their time, which can be before
    `since` though they commit after it, so they are found by run, not by time."""
    cur = conn.cursor()
    cur.execute(CHANGED_SQL, (list(jurisdictions), list(QUIET_ADAPTERS), since, since))
    return bool(cur.fetchone()[0])


@dataclass(frozen=True)
class Run:
    id: int
    jurisdiction_id: str | None  # None: a run for every jurisdiction
    kind: str
    status: str
    finished_at: datetime | None


@dataclass
class ChangeLog:
    """The runs that may have changed a count since `floor`, read once when a job starts.

    Refreshed: never; a job loads its own when it starts and drops it when it ends. A run that
    finishes, or records its first event, after the load is seen by the next job: a scope's
    `since` moves only when the scope is counted, and a count's `since` is the start of its own
    transaction, after the load, so nothing is lost, only left for the next hourly run (the same
    race the per-scope ask had between its check and its count). A scope counted before `floor`
    is asked of the database directly (`changed_since`)."""

    floor: datetime
    runs: list[Run] = field(default_factory=list)

    @classmethod
    def load(cls, conn: Any, floor: datetime) -> ChangeLog:
        cur = conn.cursor()
        cur.execute(RUNS_SQL, (floor, list(QUIET_ADAPTERS), floor, floor))
        return cls(floor, [Run(*row) for row in cur.fetchall()])

    def triggers(self, jurisdictions: Sequence[str], since: datetime) -> list[Run]:
        """The runs that changed a scope of `jurisdictions` counted at `since` (>= floor)."""
        wanted = set(jurisdictions)
        out = []
        for r in self.runs:
            if r.jurisdiction_id is not None and r.jurisdiction_id not in wanted:
                continue
            if r.kind == "live" and r.status == "running":
                out.append(r)  # running and recorded an event: changing now
            elif r.finished_at is not None and r.finished_at >= since:
                out.append(r)
        return out

    def changed_since(self, conn: Any, jurisdictions: Sequence[str], since: datetime) -> bool:
        """`changed_since` answered from the runs read at load."""
        if since < self.floor:
            return changed_since(conn, jurisdictions, since)
        return bool(self.triggers(jurisdictions, since))


def load_change_log(conn: Any, table: str, recent: str = "26 hours") -> ChangeLog:
    """The change log for one job, from the oldest `refreshed_at` in `table` (an ml table with
    that column) counted within `recent`: older scopes are recounted for their day anyway, or fall
    back to `changed_since`. With no such scope, from now."""
    cur = conn.cursor()
    cur.execute(
        f"select coalesce(min(refreshed_at), now()) from {table}"
        f" where refreshed_at > now() - interval '{recent}'"
    )
    floor = cur.fetchone()[0]
    return ChangeLog.load(conn, floor)


EVENT_SESSIONS_SQL = """
select distinct b.session_id::text
  from core.bill_events e join core.bills b on b.id = e.bill_id
 where e.run_id = any(%s::bigint[]) and b.jurisdiction_id = %s
"""


def event_sessions(conn: Any, runs: Sequence[Run], jurisdiction_id: str) -> set[str]:
    """The sessions of `jurisdiction_id` whose bills the live runs `runs` recorded events on,
    through bill_events_run."""
    ids = [r.id for r in runs if r.kind == "live"]
    if not ids:
        return set()
    cur = conn.cursor()
    cur.execute(EVENT_SESSIONS_SQL, (ids, jurisdiction_id))
    return {s for (s,) in cur.fetchall()}


VOTE_EVENTS_SQL = """
select exists (select from core.bill_events e
                where e.run_id = any(%s::bigint[]) and e.type = 'vote.recorded')
"""


def vote_recorded(conn: Any, runs: Sequence[Run]) -> bool:
    """Whether a live run in `runs` recorded a vote, or a backfill or replay is among them (it
    records no events, so it may have changed any vote)."""
    if any(r.kind != "live" for r in runs):
        return True
    if not runs:
        return False
    cur = conn.cursor()
    cur.execute(VOTE_EVENTS_SQL, ([r.id for r in runs],))
    return bool(cur.fetchone()[0])
