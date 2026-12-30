"""The daily download warning (K-1053, decision 0921).

Supabase bills every byte the database sends. Each run stores what its connection received as
`db_bytes_received` (K-1050), so once an hour the health check adds up the runs that finished in
the last 24 hours. Above the limit it opens one incident, which the health channels report once;
at or below four fifths of the limit it closes that incident without a message.
"""

from __future__ import annotations

import json
import math
import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from kestrel_ingest.health.notify import Notice
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

DOWNLOADS = "daily-downloads"  # the incident's adapter, and the cursor of the last measurement
LIMIT_SETTING = "HEALTH_DAILY_DOWNLOAD_LIMIT_GB"
DEFAULT_LIMIT_BYTES = 5 * 1000**3
# An hour, less the few seconds by which cron may start a check early.
MEASURE_EVERY = timedelta(minutes=58)
# An open incident closes at this share of the limit, so a total that hovers there warns once.
CLEAR_SHARE = 0.8

# The range on finished_at uses runs_finished; started_at alone has no index and timed out.
DOWNLOADS_SQL = """
with per_job as (
  select adapter, count(*) as runs, count(b.bytes) as recorded, sum(b.bytes) as bytes
  from ingest.runs r
  cross join lateral (select (r.counts ->> 'db_bytes_received')::bigint as bytes) b
  where r.finished_at > %s::timestamptz - interval '24 hours'
    and r.finished_at <= %s::timestamptz
  group by adapter
)
select adapter, bytes::bigint, (sum(bytes) over ())::bigint, (sum(runs) over ())::bigint,
       (sum(runs - recorded) over ())::bigint
from per_job order by bytes desc nulls last, adapter limit 5
"""


@dataclass(frozen=True)
class Downloads:
    total: int
    runs: int
    unrecorded: int  # runs of the window that stored no size
    jobs: list[tuple[str, int]]  # the five that downloaded most, largest first


def download_limit(env: Mapping[str, str] | None = None) -> int:
    """The limit in bytes: HEALTH_DAILY_DOWNLOAD_LIMIT_GB (1 GB is 1000^3 bytes), else 5 GB."""
    raw = (os.environ if env is None else env).get(LIMIT_SETTING, "").strip()
    if not raw:
        return DEFAULT_LIMIT_BYTES
    try:
        gb = float(raw)
    except ValueError:
        gb = math.nan
    if not (math.isfinite(gb) and gb > 0):
        print(
            f"health: {LIMIT_SETTING} must be a number above 0; using {_size(DEFAULT_LIMIT_BYTES)}",
            file=sys.stderr,
        )
        return DEFAULT_LIMIT_BYTES
    return round(gb * 1000**3)


def read_downloads(conn: Any, now: datetime) -> Downloads:
    cur = conn.cursor()
    cur.execute(DOWNLOADS_SQL, (now, now))
    rows = cur.fetchall()
    conn.commit()
    if not rows:
        return Downloads(0, 0, 0, [])
    _, _, total, runs, unrecorded = rows[0]
    jobs = [(r[0], int(r[1])) for r in rows if r[1] is not None]
    return Downloads(int(total or 0), int(runs), int(unrecorded), jobs)


def update_downloads(conn: Any, limit: int, now: datetime) -> bool:
    """Measure at most once an hour, and open or close the incident. Commits. False when the
    measurement failed: it is logged, and the rest of the health check goes on."""
    try:
        last = load_cursor(conn, DOWNLOADS, "").value.get("measured_at")
        if last and timedelta(0) <= now - datetime.fromisoformat(last) < MEASURE_EVERY:
            return True
        # Saved first, so a query that fails is tried again in an hour, not at every check.
        save_cursor(conn, DOWNLOADS, "", Cursor({"measured_at": now.isoformat()}))
        _record(conn, read_downloads(conn, now), limit, now)
        conn.commit()
    except Exception as e:
        conn.rollback()
        print(f"health: {DOWNLOADS} not measured ({type(e).__name__}: {e})", file=sys.stderr)
        return False
    return True


def _record(conn: Any, found: Downloads, limit: int, now: datetime) -> None:
    cur = conn.cursor()
    if found.total <= limit:
        if found.total > limit * CLEAR_SHARE:
            return  # near the limit: an open incident stays open, and none is opened
        cur.execute(
            "update ingest.health_incidents set closed_at = %s"
            " where adapter = %s and jurisdiction_id = '' and closed_at is null",
            (now, DOWNLOADS),
        )
        return
    # An open incident keeps its first figures, so a retried email has the same text and key.
    detail = {
        "kind": "downloads",
        "notified_kinds": [],
        "total": found.total,
        "limit": limit,
        "runs": found.runs,
        "unrecorded": found.unrecorded,
        "jobs": found.jobs,
    }
    cur.execute(
        "insert into ingest.health_incidents (adapter, jurisdiction_id, opened_at, reason, detail)"
        " values (%s, '', %s, 'failing', %s::jsonb)"
        " on conflict (adapter, jurisdiction_id) where closed_at is null do nothing",
        (DOWNLOADS, now, json.dumps(detail)),
    )


def _size(value: int) -> str:
    if value >= 1000**3:
        return f"{value / 1000**3:.2f}".rstrip("0").rstrip(".") + " GB"
    if value >= 1000**2:
        return f"{value / 1000**2:.0f} MB"
    return f"{value / 1000:.0f} KB"


def download_notice(opened_at: datetime, detail: dict[str, Any]) -> Notice:
    total, limit = _size(detail["total"]), _size(detail["limit"])
    clear = _size(round(detail["limit"] * CLEAR_SHARE))
    lines = [
        f"Kestrel's jobs downloaded {total} from the database in the 24 hours before"
        f" {opened_at:%Y-%m-%d %H:%M} UTC. The limit is {limit}.",
        "The jobs that downloaded most:",
        *(f"{i}. {job}: {_size(size)}" for i, (job, size) in enumerate(detail["jobs"], 1)),
    ]
    if detail["unrecorded"]:
        lines.append(
            f"{detail['unrecorded']:,} of the {detail['runs']:,} runs that finished in that time"
            " recorded no download size, so the real total may be higher."
        )
    lines += [
        "This counts only the jobs' own downloads, as recorded in the run log. It does not count"
        " what the website reads, or jobs that keep no run log.",
        f"You get this once. It is sent again only if the total falls to {clear} and then passes"
        f" {limit} again.",
    ]
    return Notice(
        "alert",
        f"Kestrel downloads: {total} in 24 hours, over the {limit} limit",
        "\n".join(lines),
        f"{DOWNLOADS}|{opened_at.isoformat()}",
    )
