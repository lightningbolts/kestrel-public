"""The priority of a version's `fetch_text` job (decisions 0221 and 0312).

Kept apart from the text job, as `hosts` is, so the committer can queue text without importing
it. One rule for every caller: the normalizer when it stores a version, the scheduled backlog,
and the cleanup command.

| Priority | Version |
| --- | --- |
| 1 | A reader asked for it (`text/requests.py`) |
| 5 | A live run stored it (the job's default) |
| 6 | Current session, the bill has an action in the last 90 days |
| 7 | Current session, the rest |
| 8 | Older sessions |
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

LIVE = 5


def _session_order(t: str = "") -> str:
    p = f"{t}." if t else ""
    return (
        f"coalesce({p}start_date, case when {p}identifier ~ '^[0-9]{{4}}'"
        f" then make_date(left({p}identifier, 4)::int, 1, 1) end) desc nulls last,"
        f" {p}identifier desc"
    )


# Each jurisdiction's current session: the newest top-level one, as the web app picks it
# (currentSession in apps/web/lib/data/public.ts).
CURRENT_SESSIONS = f"""
select distinct on (jurisdiction_id) id from core.sessions
where kind in ('biennium', 'congress', 'regular') and parent_id is null
order by jurisdiction_id, {_session_order()}
"""

# The tier of the bill aliased `b`, inside a query that has `cur` as CURRENT_SESSIONS.
TIER = """
case when b.session_id in (select id from cur)
  then case when b.last_action_on >= current_date - 90 then 6 else 7 end
  else 8 end
"""

# The tier of one bill (%s: its id), with no `cur` CTE: its own jurisdiction's sessions only.
_BILL_TIER = f"""
select case when b.session_id = (
    select s.id from core.sessions s
    where s.jurisdiction_id = b.jurisdiction_id
      and s.kind in ('biennium', 'congress', 'regular') and s.parent_id is null
    order by {_session_order("s")}
    limit 1)
  then case when b.last_action_on >= current_date - 90 then 6 else 7 end
  else 8 end
from core.bills b where b.id = %s
"""


def queue_fetches(cur: Any, bill_id: Any, version_ids: Sequence[Any], *, live: bool) -> int:
    """Queue one `fetch_text` job per version of one bill, in one statement, inside the caller's
    transaction: priority 5 from a live run, else the bill's tier (6, 7 or 8), so a bulk load
    never crowds out live work. An open job for the version is kept as it is. Returns how many
    were new. The caller leaves out URLs no job may read (`hosts.no_text_job`)."""
    ids = [str(v) for v in version_ids]
    if not ids:
        return 0
    cur.execute(
        "insert into ingest.jobs (kind, payload, dedupe_key, priority)"
        " select 'fetch_text', jsonb_build_object('version_id', x.v), 'fetch_text:' || x.v,"
        f" case when %s then {LIVE} else coalesce(({_BILL_TIER}), 8) end"
        " from unnest(%s::text[]) with ordinality as x(v, i) order by x.i"
        " on conflict do nothing",
        (live, str(bill_id), ids),
    )
    return max(int(cur.rowcount), 0)
