"""One-off cleanup of the text queue (K-234, decision 0312).

    python -m kestrel_ingest.text.cleanup [--dry-run]

Run once on the worker after the K-234 deploy; running it again is harmless. It:

* closes every pending `fetch_text` job no text job may read: its version is gone, or its URL is
  one `hosts.no_text_job` refuses (no URL, a bill page, or a site behind a bot challenge, such
  as leginfo.legislature.ca.gov, whose text comes from the pubinfo zips, decision 0272). Each
  is marked dead with the reason in `last_error`; no row is deleted. The backlog never queues
  such a version again (it skips dead jobs and unreachable sites).
* puts running `fetch_text` jobs whose lease ran out back to pending, or dead when they used
  their attempts (`jobs.expire_leases`): the jobs a host-spread claim never reached.
* raises the pending text jobs of current-session bills to their tier (6 or 7,
  `backfill.raise_open`), so jobs queued at 8 before the bill turned current move up.

Writes no events and no deliveries (rule 5). Connects as the normalizer.
"""

from __future__ import annotations

import argparse
import sys
from typing import Any

from kestrel_ingest.jobs import expire_leases
from kestrel_ingest.text import backfill
from kestrel_ingest.text.hosts import NO_TEXT_JOB_HOSTS, no_text_job

# Jobs closed per statement and per commit, so no transaction holds many rows for long.
BATCH = 5000

GONE = "closed by K-234 cleanup: the version is gone"
NO_TEXT = "closed by K-234 cleanup: no text job reads this URL (a bill page or a bot challenge)"

# The pending fetch_text jobs that may be closed: those of the hosts no_text_job can refuse, and
# those whose version has no URL (no host) or no row. The URL check itself is no_text_job's.
_CANDIDATES = """
select j.id, v.id is not null, v.url
from ingest.jobs j
left join core.bill_versions v on v.id::text = j.payload ->> 'version_id'
where j.kind = 'fetch_text' and j.status = 'pending'
  and (j.host = any(%s::text[]) or j.host is null)
order by j.id
"""


def closable(conn: Any) -> dict[str, list[int]]:
    """The ids of the pending fetch_text jobs to close, by reason."""
    hosts = sorted(NO_TEXT_JOB_HOSTS)
    cur = conn.cursor()
    cur.execute("set local statement_timeout = '10min'")
    cur.execute(_CANDIDATES, (hosts,))
    out: dict[str, list[int]] = {GONE: [], NO_TEXT: []}
    for job_id, found, url in cur.fetchall():
        if not found:
            out[GONE].append(int(job_id))
        elif no_text_job(url):
            out[NO_TEXT].append(int(job_id))
    conn.commit()
    return out


def close(conn: Any, ids: list[int], reason: str) -> int:
    """Mark these jobs dead with `reason`, if they are still pending. Returns how many."""
    cur = conn.cursor()
    closed = 0
    for i in range(0, len(ids), BATCH):
        cur.execute(
            "update ingest.jobs set status = 'dead', finished_at = now(), last_error = %s"
            " where id = any(%s::bigint[]) and kind = 'fetch_text' and status = 'pending'",
            (reason, ids[i : i + BATCH]),
        )
        closed += max(int(cur.rowcount), 0)
        conn.commit()
    return closed


def run(conn: Any, *, dry_run: bool = False) -> dict[str, int]:
    found = closable(conn)
    counts = {"gone": len(found[GONE]), "no_text_job": len(found[NO_TEXT])}
    if dry_run:
        return counts
    counts["closed_gone"] = close(conn, found[GONE], GONE)
    counts["closed_no_text_job"] = close(conn, found[NO_TEXT], NO_TEXT)
    cur = conn.cursor()
    for status, n in expire_leases(cur, ["fetch_text"]).items():
        counts[f"lease_expired_{status}"] = n
    conn.commit()
    counts["raised"] = backfill.raise_open(conn)
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="count only, change nothing")
    args = parser.parse_args(argv)

    from kestrel_ingest.db import connect
    from kestrel_ingest.text.worker import _normalizer_url

    conn = connect(_normalizer_url())
    try:
        counts = run(conn, dry_run=args.dry_run)
    finally:
        conn.close()
    print(f"text cleanup{' (dry run)' if args.dry_run else ''}: {counts}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
