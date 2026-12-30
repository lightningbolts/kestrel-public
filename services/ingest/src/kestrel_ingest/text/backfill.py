"""Queue text fetches for stored versions that have no text yet (decision 0046).

    python -m kestrel_ingest.text.backfill [--jurisdiction wa] [--limit N] [--dry-run]
    python -m kestrel_ingest.text.backfill --detail | --related
    python -m kestrel_ingest.text.backfill --embed | --direction [--jurisdiction wa] [--limit N]
    python -m kestrel_ingest.text.backfill --backlog [--jurisdiction mt] [--per-host N] [--dry-run]

A backfill run stores version links but queues no `fetch_text` job (decision 0008), so the
history loads (K-03, K-04, the first Washington run) left every version without text. This
command queues one `fetch_text` job per such version, at a lower priority than the jobs live
runs queue, and the text worker (cron, every 5 minutes) works through them at the polite rate.

* Text jobs write lines, diffs, and summary jobs, never events or deliveries (rule 5 holds).
* Skips removed versions, versions with text, versions with an open fetch job, and versions
  whose last fetch job is dead (a scanned PDF, a page that is not the version's text, or a job
  that died before a later fix to the reading). `--retry-dead` queues those again, so a deploy
  that reads more documents can fix them: `python -m kestrel_ingest.text.backfill --retry-dead`
  (the worker job `text-retry-dead`, decisions 0077 and 0100).
* `--sections` queues versions whose text is stored but that have no section past the title,
  so the job splits the stored text again with no new fetch (decision 0056).
* `--detail` queues a `summarize_detail` job for the newest version with text of each bill that
  has no detailed summary or no summary lengths (K-61, decision 0072) at the current prompt
  versions, and `--related` a `related_bills` job
  for each bill with text and no current signature (decision 0065). The worker's daily limit
  paces the detail jobs.
* `--backlog` is the scheduled form (cron, hourly; decision 0221). It keeps up to
  `--per-host` (default 5,000) text jobs pending for each site, so every site always has work
  and no site's backlog crowds out another's, and fills each site's share in order: bills in
  their jurisdiction's current session first, then by latest action date, newest first. Bills
  of the current session with an action in the last 90 days get priority 6, the rest of the
  current session 7, older sessions 8 (live runs queue at 5, a reader's request at 1). It also
  raises the jobs already pending for current-session bills to those priorities, a thousand
  bills a statement. The fleet's hourly and idle calls read current-session bills only; once a
  day, and on a manual `--backlog`, the read covers every session (K-312, decision 0385). It
  skips the
  versions --retry-dead would skip, except one whose job died a day ago or more because its
  site did not answer (decision 0293), and sites that answer with a bot challenge
  (`hosts.UNREACHABLE_HOSTS`). The backlog drains on its own this way: each run tops the sites
  up again until no version without text is left. With `--jurisdiction` it reads and queues
  that jurisdiction's versions only, at the same tiers and per-site cap: the way to queue a
  state's text after a fix to its reading (K-358, decision 0429), as in
  `python -m kestrel_ingest.text.backfill --backlog --jurisdiction mt --dry-run`.
* Connects as the normalizer (KESTREL_NORMALIZER_DATABASE_URL), which may insert jobs.
"""

from __future__ import annotations

import argparse
import sys
from typing import Any

from kestrel_ingest.backfill.seed import US
from kestrel_ingest.db import connect
from kestrel_ingest.text import detail, direction, embeddings, lengths, related, tiers
from kestrel_ingest.text.hosts import NO_ANSWER, UNREACHABLE_HOSTS
from kestrel_ingest.text.worker import _normalizer_url

# A version whose fetch died because its site did not answer is queued again this long after
# (decision 0293): the site may be back.
NO_ANSWER_RETRY = "1 day"

# Live runs queue fetch_text at the default priority 5 (1 runs first); history waits behind them.
PRIORITY = 8

_SELECT = """
select v.id
from core.bill_versions v
join core.bills b on b.id = v.bill_id
where v.text_sha256 is null
  and v.removed_at is null
  and (%s::text is null or b.jurisdiction_id = %s::text)
  and not exists (
    select 1 from ingest.jobs j
    where j.kind = 'fetch_text' and j.payload ->> 'version_id' = v.id::text
      and (j.status in ('pending', 'running') or (j.status = 'dead' and not %s))
  )
order by v.version_date desc nulls last, v.id
"""

# Versions whose text is stored but that have no section past the title (decision 0056). A
# fetch_text job for a version with text fetches nothing; it only splits the stored text again.
_UNSPLIT = """
select v.id
from core.bill_versions v
join core.bills b on b.id = v.bill_id
where v.text_object_key is not null
  and v.removed_at is null
  and (%s::text is null or b.jurisdiction_id = %s::text)
  and not exists (
    select 1 from core.bill_version_sections s where s.version_id = v.id and s.ordinal > 0
  )
  and not exists (
    select 1 from ingest.jobs j
    where j.kind = 'fetch_text' and j.payload ->> 'version_id' = v.id::text
      and j.status in ('pending', 'running')
  )
order by v.version_date desc nulls last, v.id
"""


# The newest version with text of each bill (K-54): what the detail and related backfills read.
_NEWEST = """
select distinct on (v.bill_id) v.id, v.bill_id, b.introduced_on
from core.bill_versions v
join core.bills b on b.id = v.bill_id
where v.text_object_key is not null
  and v.removed_at is null
  and (%s::text is null or b.jurisdiction_id = %s::text)
order by v.bill_id, v.ordinal desc, v.version_date desc nulls last, v.id
"""

_NO_DETAIL = f"""
select n.id from ({_NEWEST}) n
where not exists (
  select 1 from core.detailed_summaries d where d.version_id = n.id and d.prompt_version = %s
) or not exists (
  select 1 from core.summary_lengths l where l.version_id = n.id and l.prompt_version = %s
)
order by n.introduced_on desc nulls last, n.id
"""

_NO_SIGNATURE = f"""
select n.bill_id from ({_NEWEST}) n
where not exists (
  select 1 from core.bill_minhash m
  where m.bill_id = n.bill_id and m.version_id = n.id and m.minhash_version = %s
)
order by n.introduced_on desc nulls last, n.bill_id
"""


_NO_DIRECTION = f"""
select n.bill_id from (
  select distinct on (v.bill_id) v.id, v.bill_id, b.introduced_on, d.prompt_version
  from core.detailed_summaries d join core.bill_versions v on v.id = d.version_id
  join core.bills b on b.id = v.bill_id
  where v.removed_at is null and b.removed_at is null
    and (%s::text is null or b.jurisdiction_id = %s::text)
  order by v.bill_id, {direction.ORDER}, d.created_at desc, d.prompt_version desc
) n where not exists (
  select 1 from core.policy_directions p where p.bill_id = n.bill_id
    and p.prompt_version = %s and p.version_id = n.id
    and p.summary_prompt_version = n.prompt_version
) and not exists (
  select 1 from ingest.jobs j where j.kind = 'policy_direction'
    and j.dedupe_key = 'policy_direction:' || n.bill_id and j.status in ('pending', 'running')
)
order by n.introduced_on desc nulls last, n.bill_id
"""


_NO_EMBEDDING = f"""
select n.bill_id from ({_NEWEST}) n
join core.bills b on b.id = n.bill_id and b.removed_at is null
where not exists (
  select 1 from ml.bill_embeddings e
  where e.bill_id = n.bill_id and e.version_id = n.id and e.model_version = %s
) and not exists (
  select 1 from ingest.jobs j where j.kind = 'embed_bill'
    and j.dedupe_key = 'embed_bill:' || n.bill_id::text and j.status in ('pending','running')
)
order by n.introduced_on desc nulls last, n.bill_id
"""


def due_extras(conn: Any, kind: str, jurisdiction: str | None, limit: int | None) -> list[str]:
    """Newest version ids for details, bill ids for the comparison and direction jobs."""
    sql, marks = {
        "detail": (_NO_DETAIL, [detail.DETAIL_PROMPT_VERSION, lengths.LENGTHS_PROMPT_VERSION]),
        "related": (_NO_SIGNATURE, [related.MINHASH_VERSION]),
        "embed": (_NO_EMBEDDING, [embeddings.MODEL_VERSION]),
        "direction": (_NO_DIRECTION, [direction.PROMPT_VERSION]),
    }[kind]
    params: list[Any] = [jurisdiction, jurisdiction, *marks]
    if limit is not None:
        sql += " limit %s"
        params.append(limit)
    cur = conn.cursor()
    cur.execute(sql, tuple(params))
    return [str(r[0]) for r in cur.fetchall()]


def queue_extras(conn: Any, kind: str, ids: list[str]) -> int:
    """Queue the text jobs at backfill priority. Returns how many were new."""
    cur = conn.cursor()
    queued = 0
    if kind == "direction":
        for start in range(0, len(ids), BATCH):
            queued += direction.queue(cur, ids[start : start + BATCH], priority=PRIORITY + 1)
            conn.commit()
        return queued
    if kind == "embed":
        for start in range(0, len(ids), BATCH):
            queued += embeddings.queue_many(cur, ids[start : start + BATCH], PRIORITY)
            conn.commit()
        return queued
    if kind == "related":
        for start in range(0, len(ids), BATCH):
            queued += related.queue_related_many(
                cur, ids[start : start + BATCH], priority=PRIORITY + 1
            )
            conn.commit()
        return queued
    for i in ids:
        queued += detail.queue_detail(cur, i, priority=PRIORITY + 1)
    conn.commit()
    return queued


def jurisdiction_id(code: str) -> str:
    code = code.lower()
    if code == "us":
        return US
    return f"ocd-jurisdiction/country:us/state:{code}/government"


def due_versions(
    conn: Any,
    jurisdiction: str | None,
    limit: int | None,
    retry_dead: bool = False,
    sections: bool = False,
) -> list[str]:
    cur = conn.cursor()
    params: list[Any] = [jurisdiction, jurisdiction]
    if sections:
        sql = _UNSPLIT
    else:
        sql = _SELECT
        params.append(retry_dead)
    if limit:
        sql += " limit %s"
        params.append(limit)
    cur.execute(sql, tuple(params))
    return [str(r[0]) for r in cur.fetchall()]


# Versions queued per statement and per commit: one round trip each, so a large backfill
# finishes well inside the worker job's time limit, and a cut-off run keeps what it queued.
BATCH = 1000


def queue(conn: Any, version_ids: list[str]) -> int:
    """Queue one fetch_text job per version. Returns how many were new."""
    cur = conn.cursor()
    queued = 0
    for i in range(0, len(version_ids), BATCH):
        cur.execute(
            "insert into ingest.jobs (kind, payload, dedupe_key, priority)"
            " select 'fetch_text', jsonb_build_object('version_id', v), 'fetch_text:' || v, %s"
            " from unnest(%s::text[]) as v on conflict do nothing",
            (PRIORITY, version_ids[i : i + BATCH]),
        )
        queued += max(cur.rowcount, 0)
        conn.commit()
    return queued


# The scheduled backlog (decision 0221): each version's priority is its bill's tier
# (`text/tiers.py`): 6 for a current-session bill with an action in the last 90 days, 7 for the
# rest of the current session, 8 for older sessions.
_CURRENT = tiers.CURRENT_SESSIONS
_TIER = tiers.TIER

# The pending jobs of one batch of current-session bills (%s: the bill ids), raised to their
# tier. A job of an older session's bill is at its tier (8) already: no job queues lower.
_RAISE = f"""
with cur as ({_CURRENT})
update ingest.jobs j set priority = t.tier
from (
  select v.id, {_TIER} as tier
  from core.bills b join core.bill_versions v on v.bill_id = b.id
  where b.id = any(%s::uuid[])
    and v.text_sha256 is null and v.text_object_key is null and v.removed_at is null
) t
where j.kind = 'fetch_text' and j.status = 'pending' and j.dedupe_key = 'fetch_text:' || t.id
  and j.priority > t.tier
"""

# The current-session bills that have a pending job _RAISE would raise, in one statement a run:
# each current session's bills through the (session_id, bill_type, base_number) key, their
# versions with no text through bill_versions_no_text, and each version's pending job through
# jobs_open_dedupe. It sends only those bills. Before K-706 the run read every bill of every
# current session, one statement a session (13,784 calls and 46.7 million rows in eleven days),
# to raise the jobs of a few (decision 0687).
_RAISE_BILLS = f"""
with cur as ({_CURRENT})
select distinct b.id
from cur c
join core.bills b on b.session_id = c.id
join core.bill_versions v on v.bill_id = b.id
join ingest.jobs j on j.kind = 'fetch_text' and j.status = 'pending'
  and j.dedupe_key = 'fetch_text:' || v.id
where v.text_sha256 is null and v.text_object_key is null and v.removed_at is null
  and j.priority > {_TIER}
order by b.id
"""

# One anti-join a status set, not one with an OR: each matches a partial index (jobs_open_dedupe,
# jobs_dead_dedupe). With the OR the planner read all of ingest.jobs (880 MB) a call (K-753).
# The text columns move together (`commit.set_version_texts`, `clear_version_text`), so
# `text_sha256 is null` adds no condition; it lets the partial index bill_versions_no_text serve
# the read. `source` joins every session's versions, or the current sessions' only.
_BACKLOG_SQL = """
with cur as ({current}),
open as (
  select host, count(*) as n from ingest.jobs
  where kind = 'fetch_text' and status in ('pending', 'running') and host is not null
  group by host
),
due as (
  select v.id, ingest.url_host(v.url) as host, {tier} as tier,
         b.last_action_on, v.ordinal
  from {source}
  where v.text_sha256 is null and v.text_object_key is null and v.removed_at is null
    and v.url is not null
    and ingest.url_host(v.url) <> all(%s)
    and (%s::text is null or b.jurisdiction_id = %s::text)
    and not exists (
      select 1 from ingest.jobs j
      where j.kind = 'fetch_text' and j.dedupe_key = 'fetch_text:' || v.id
        and j.status in ('pending', 'running'))
    and not exists (
      select 1 from ingest.jobs j
      where j.kind = 'fetch_text' and j.dedupe_key = 'fetch_text:' || v.id
        and j.status = 'dead' and not coalesce(
          j.last_error like '%%{no_answer}%%'
          and j.finished_at < now() - interval '{retry}', false))
),
ranked as (
  select d.*, row_number() over (
    partition by d.host order by d.tier, d.last_action_on desc nulls last, d.ordinal desc, d.id
  ) as n
  from due d
)
select r.id, r.tier from ranked r
left join open o on o.host = r.host
where r.host is not null and r.n <= %s - coalesce(o.n, 0)
order by r.tier, r.last_action_on desc nulls last, r.ordinal desc, r.id
"""


def _backlog_sql(source: str) -> str:
    return _BACKLOG_SQL.format(
        current=_CURRENT, tier=_TIER, source=source, no_answer=NO_ANSWER, retry=NO_ANSWER_RETRY
    )


# Every session's versions, as the backlog read them before K-312.
_BACKLOG = _backlog_sql("core.bill_versions v join core.bills b on b.id = v.bill_id")
# The current sessions' versions only, from their bills: the fleet's hourly and idle read.
_BACKLOG_CURRENT = _backlog_sql(
    "cur c join core.bills b on b.session_id = c.id join core.bill_versions v on v.bill_id = b.id"
)

# Pending text jobs kept per site by the scheduled backlog.
PER_HOST = 5000


def backlog(
    conn: Any, per_host: int = PER_HOST, *, older: bool = True, jurisdiction: str | None = None
) -> list[tuple[str, int]]:
    """(version id, priority) of the versions the scheduled backlog queues next, in order.
    `older=False` reads the current sessions' versions only (tiers 6 and 7), through the
    sessions' bills; `older=True` reads every session's versions with no text. `jurisdiction`
    reads one jurisdiction's versions only (`--backlog --jurisdiction`, K-358)."""
    cur = conn.cursor()
    # The every-session read passes over every version with no text: not bound by a pooled
    # role's default.
    cur.execute("set local statement_timeout = '10min'")
    cur.execute(
        _BACKLOG if older else _BACKLOG_CURRENT,
        (sorted(UNREACHABLE_HOSTS), jurisdiction, jurisdiction, per_host),
    )
    return [(str(r[0]), int(r[1])) for r in cur.fetchall()]


def raise_open(conn: Any) -> int:
    """Raise the pending text jobs of current-session bills to their tier, `BATCH` bills a
    statement with a commit after each, so no statement reads more than a thousand bills'
    versions. Reads only the bills with a job to raise, once a run. Returns how many."""
    cur = conn.cursor()
    cur.execute(_RAISE_BILLS)
    bills = [str(r[0]) for r in cur.fetchall()]
    conn.commit()
    n = 0
    for i in range(0, len(bills), BATCH):
        cur.execute(_RAISE, (bills[i : i + BATCH],))
        n += max(int(cur.rowcount), 0)
        conn.commit()
    return n


def queue_tiered(conn: Any, due: list[tuple[str, int]]) -> int:
    """Queue one fetch_text job per version at its own priority, in the given order, so the
    job ids (the claim's last tie-break) follow it. Returns how many were new."""
    cur = conn.cursor()
    queued = 0
    for i in range(0, len(due), BATCH):
        part = due[i : i + BATCH]
        cur.execute(
            "insert into ingest.jobs (kind, payload, dedupe_key, priority)"
            " select 'fetch_text', jsonb_build_object('version_id', v), 'fetch_text:' || v, p"
            " from unnest(%s::text[], %s::smallint[]) with ordinality as x(v, p, i)"
            " order by x.i on conflict do nothing",
            ([v for v, _ in part], [p for _, p in part]),
        )
        queued += max(cur.rowcount, 0)
        conn.commit()
    return queued


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--jurisdiction", help="two-letter state code, or 'us' for Congress")
    parser.add_argument("--limit", type=int, help="queue at most this many (newest first)")
    parser.add_argument("--retry-dead", action="store_true", help="queue dead versions again")
    parser.add_argument("--dry-run", action="store_true", help="count only, queue nothing")
    parser.add_argument(
        "--sections",
        action="store_true",
        help="queue versions with text but no section past the title, to split them again",
    )
    extras = {
        "detail": detail.KIND,
        "related": related.KIND,
        "embed": embeddings.KIND,
        "direction": direction.KIND,
    }
    extra = parser.add_mutually_exclusive_group()
    extra.add_argument(
        "--detail",
        action="store_true",
        help="queue detailed summaries and summary lengths of each bill's newest text",
    )
    extra.add_argument("--embed", action="store_true", help="queue policy embeddings")
    extra.add_argument(
        "--related", action="store_true", help="queue related-bill lists for bills with text"
    )
    extra.add_argument("--direction", action="store_true", help="queue policy directions")
    parser.add_argument(
        "--backlog",
        action="store_true",
        help="the scheduled run: top every site up to --per-host pending jobs, newest first",
    )
    parser.add_argument("--per-host", type=int, default=PER_HOST)
    args = parser.parse_args(argv)
    j = jurisdiction_id(args.jurisdiction) if args.jurisdiction else None
    conn = connect(_normalizer_url())
    try:
        if args.backlog:
            raised = 0 if args.dry_run else raise_open(conn)
            tiered = backlog(conn, args.per_host, jurisdiction=j)
            conn.commit()
            if args.dry_run:
                print(f"{len(tiered)} versions due; dry run, nothing queued")
            else:
                print(
                    f"raised {raised} open jobs; queued {queue_tiered(conn, tiered)}"
                    f" of {len(tiered)}"
                )
            return 0
        kind = next((key for key in extras if getattr(args, key)), None)
        if kind:
            ids = due_extras(conn, kind, j, args.limit)
            conn.commit()
            job = extras[kind]
            if args.dry_run:
                print(f"{len(ids)} need {job}; dry run, nothing queued")
            else:
                print(f"{len(ids)} need {job}; queued {queue_extras(conn, kind, ids)} jobs")
            return 0
        due = due_versions(conn, j, args.limit, args.retry_dead, args.sections)
        conn.commit()
        need = "need sections" if args.sections else "need text"
        if args.dry_run:
            print(f"{len(due)} versions {need}; dry run, nothing queued")
        else:
            print(f"{len(due)} versions {need}; queued {queue(conn, due)} fetch_text jobs")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
