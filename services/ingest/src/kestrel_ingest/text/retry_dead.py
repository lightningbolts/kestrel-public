"""Put dead `fetch_text` jobs back in the queue after a fix (K-251).

    python -m kestrel_ingest.text.retry_dead --reason '<substring>' --host <host> [--dry-run]

A text job that fails for good is marked dead with its reason in `last_error`, and the backlog
never queues its version again. When a deploy fixes the cause (K-251 taught the HTML reader
Alaska's and South Carolina's pages), this sets the dead jobs of one host whose `last_error`
holds `--reason` back to pending, with their attempts reset, so the fleet fetches them again.
A job whose version already has an open text job (the same dedupe key, pending or running) is
left dead, and of two dead jobs with one key only the newest is retried, so the one open job
per key rule holds. Running it again is harmless: a retried job is no longer dead.

Writes no events and no deliveries (rule 5). Connects as the normalizer.
"""

from __future__ import annotations

import argparse
import sys
from typing import Any

# Jobs set back per statement and per commit, so no transaction holds many rows for long.
BATCH = 5000

_CANDIDATES = """
select j.id, j.dedupe_key
from ingest.jobs j
where j.kind = 'fetch_text' and j.status = 'dead' and j.host = %s
  and strpos(coalesce(j.last_error, ''), %s) > 0
  and not exists (
    select 1 from ingest.jobs o
    where o.kind = j.kind and o.dedupe_key = j.dedupe_key and o.status in ('pending', 'running')
  )
order by j.id desc
"""


def candidates(conn: Any, host: str, reason: str) -> list[int]:
    """The ids of the dead fetch_text jobs to retry, one per dedupe key (the newest)."""
    cur = conn.cursor()
    cur.execute(_CANDIDATES, (host, reason))
    ids: list[int] = []
    keys: set[str] = set()
    for job_id, key in cur.fetchall():
        if key is not None:
            if key in keys:
                continue
            keys.add(key)
        ids.append(int(job_id))
    conn.commit()
    return sorted(ids)


def retry(conn: Any, ids: list[int]) -> int:
    """Set these jobs back to pending, if they are still dead. Returns how many."""
    cur = conn.cursor()
    done = 0
    for i in range(0, len(ids), BATCH):
        cur.execute(
            "update ingest.jobs set status = 'pending', attempts = 0, run_after = now(),"
            " locked_by = null, locked_at = null, finished_at = null"
            " where id = any(%s::bigint[]) and kind = 'fetch_text' and status = 'dead'",
            (ids[i : i + BATCH],),
        )
        done += max(int(cur.rowcount), 0)
        conn.commit()
    return done


def run(conn: Any, host: str, reason: str, *, dry_run: bool = False) -> dict[str, int]:
    if not reason.strip() or not host.strip():
        raise ValueError("--reason and --host must not be empty")
    ids = candidates(conn, host, reason)
    counts = {"matching": len(ids)}
    if not dry_run:
        counts["retried"] = retry(conn, ids)
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--reason", required=True, help="a substring of the jobs' last_error")
    parser.add_argument("--host", required=True, help="the jobs' host, e.g. www.akleg.gov")
    parser.add_argument("--dry-run", action="store_true", help="count only, change nothing")
    args = parser.parse_args(argv)

    from kestrel_ingest.db import connect
    from kestrel_ingest.text.worker import _normalizer_url

    conn = connect(_normalizer_url())
    try:
        counts = run(conn, args.host, args.reason, dry_run=args.dry_run)
    finally:
        conn.close()
    print(f"retry dead fetch_text{' (dry run)' if args.dry_run else ''}: {counts}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
