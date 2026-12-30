"""Recompute stored bills' last action date and died stage, quietly (decision 0108).

    python -m kestrel_ingest.pipeline.restage [--dry-run] --all
    python -m kestrel_ingest.pipeline.restage [--dry-run] <abbr> [<abbr> ...]

For each jurisdiction (`us`, `wa`, `ar`, ...), with that jurisdiction's own date as today
(AGENTS.md rule 7), `commit.restage_bills` sets `last_action_on` to the latest stored action
that has happened, sets a bill whose stored actions say it died to dead, and corrects a bill
stored dead whose stored actions now walk elsewhere (decision 0848). A bill that is not fetched
again still gets its last action when a scheduled action's day comes, which is why cron runs
this every day. It records no events and writes no deliveries (rule 5) and leaves `changed_at`
alone. `--dry-run` prints the counts and up to 5 example bills per changed stage pair and rolls
back.

A pass that changed any bill of a jurisdiction logs a `replay` run for it (adapter `restage`)
after its commit, so the hourly dashboard job, which recounts a state only after a run for it,
counts the new stages (decision 0146). A replay run is not a live run, so the health check does
not take it for a source.

Connects with KESTREL_NORMALIZER_DATABASE_URL, the one writer of core (rule 2). Each
jurisdiction commits on its own. Production runs it from the worker, never from a laptop.
"""

from __future__ import annotations

import os
import sys
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.db import connect
from kestrel_ingest.pipeline.commit import restage_bills
from kestrel_ingest.pipeline.runs import finish_run, start_run

ADAPTER = "restage"

_JURISDICTIONS = (
    "select j.id, j.abbr, j.timezone, coalesce(bool_or(c.kind = 'unicameral'), false)"
    " from core.jurisdictions j left join core.chambers c on c.jurisdiction_id = j.id"
    " where j.kind in ('federal', 'state', 'territory', 'district')"
    " and (%s or j.abbr = any(%s)) group by j.id, j.abbr, j.timezone order by j.abbr"
)


def local_today(timezone: str, now: datetime | None = None) -> date:
    return (now or datetime.now(UTC)).astimezone(ZoneInfo(timezone)).date()


def run(
    conn: Any,
    abbrs: list[str],
    *,
    dry_run: bool = False,
    now: datetime | None = None,
    examples: dict[str, dict[str, list[str]]] | None = None,
) -> dict[str, dict[str, int]]:
    """Restage the named jurisdictions (every one for an empty list). Returns counts by abbr.
    With `dry-run`, `examples` receives up to 5 bill identifiers per changed pair per abbr."""
    cur = conn.cursor()
    cur.execute(_JURISDICTIONS, (not abbrs, abbrs))
    out: dict[str, dict[str, int]] = {}
    for jurisdiction_id, abbr, timezone, unicameral in cur.fetchall():
        shown: dict[str, list[str]] | None = {} if examples is not None else None
        out[abbr] = restage_bills(
            conn.cursor(),
            jurisdiction_id,
            local_today(timezone, now),
            unicameral=bool(unicameral),
            examples=shown,
        )
        if shown is not None and examples is not None:
            examples[abbr] = shown
        if dry_run:
            conn.rollback()
            continue
        conn.commit()
        if out[abbr]["last_action_moved"] or out[abbr]["died"] or out[abbr].get("revived", 0):
            run_id = start_run(conn, ADAPTER, jurisdiction_id, "replay")
            finish_run(conn, run_id, "succeeded", out[abbr], [])
    return out


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    dry_run = "--dry-run" in args
    every = "--all" in args
    abbrs = [a.lower() for a in args if not a.startswith("--")]
    if every == bool(abbrs):
        print("usage: restage [--dry-run] (--all | <abbr> ...)", file=sys.stderr)
        return 2
    url = os.environ.get("KESTREL_NORMALIZER_DATABASE_URL")
    if not url:
        print("KESTREL_NORMALIZER_DATABASE_URL is not set (see .env.example)", file=sys.stderr)
        return 2
    conn = connect(url)
    examples: dict[str, dict[str, list[str]]] | None = {} if dry_run else None
    try:
        counts = run(conn, abbrs, dry_run=dry_run, examples=examples)
    finally:
        conn.close()
    unknown = sorted(set(abbrs) - set(counts))
    for abbr, c in counts.items():
        print(abbr, c)
        for pair, ids in sorted((examples or {}).get(abbr, {}).items()):
            print(f"  {pair}: {', '.join(ids)}")
    if unknown:
        print(f"unknown jurisdictions: {unknown}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
