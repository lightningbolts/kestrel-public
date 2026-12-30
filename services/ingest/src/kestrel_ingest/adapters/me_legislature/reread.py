"""Read some Maine bills again by item id, as a backfill run (K-374, decision 0444).

    python -m kestrel_ingest.adapters.me_legislature.reread [--dry-run] <item id> [...]

For a bill that no run could store (LD 1149 and LD 2239, citizen-initiated, before decision
0444). The live runner would store such a bill as live, and its whole history would alert; a
backfill run writes the rows and no events and no deliveries (rule 5). Each read is stored raw
first (rule 3). The runner's cursor is not read or saved.

`--dry-run` fetches and parses only: it prints each bill's key, origin, and action count, and
writes nothing (no run row, no raw object, no bill). Run it under the live runner's lock
(`flock /tmp/kestrel-me-legislature.lock ...`) so the two never overlap.
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime
from typing import Any

from kestrel_ingest.adapters.me_legislature import endpoints, live, parse
from kestrel_ingest.adapters.me_legislature.parse import ME, SOURCE
from kestrel_ingest.db import connect
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, Fetcher, RunContext
from kestrel_ingest.http import PoliteClient, live_user_agent
from kestrel_ingest.lease import LeasedConnection
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult

USAGE = "usage: python -m kestrel_ingest.adapters.me_legislature.reread [--dry-run] <item id> ..."


def dry_run(client: Fetcher, item_ids: list[int]) -> list[str]:
    """Fetch and parse, one bill a read; return one line per item. Writes nothing."""
    legislatures = parse.sessions(client.get(endpoints.sessions()).body)
    people = parse.members(client.get(endpoints.members()).body)
    out = []
    for item_id in item_ids:
        found = parse.items(client.get(endpoints.items_by_id([item_id])).body)
        if not found:
            out.append(f"item {item_id}: not a bill (no LD number) or not found")
            continue
        try:
            snap = parse.snapshot(found[0], legislatures, people)
        except ValueError as e:
            out.append(f"item {item_id}: {type(e).__name__}: {e}")
            continue
        out.append(
            f"item {item_id}: {snap.source_key} origin {snap.origin_chamber_id}"
            f" actions {len(snap.actions)} sponsors {len(snap.sponsors)} votes {len(snap.votes)}"
        )
    return out


def reread(
    conn: Any, client: Fetcher, store: RawStore, item_ids: list[int], *, now: datetime | None = None
) -> RunResult:
    """One backfill run that reads these items, one bill a read."""
    now = now or datetime.now(UTC)
    today = live.local_today(now)

    def make_context(*args: Any) -> live._Run:
        return live._Run(*args)

    def work(ctx: RunContext) -> None:
        assert isinstance(ctx, live._Run)
        legislatures, people, _ = ctx.reference()
        adapter = ctx.adapter(legislatures, people)
        ctx.read(adapter, "backfill", [str(i) for i in item_ids], batch=1)
        ctx.counts["bills"] = len(adapter.parsed)

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=ME,
        kind="backfill",
        now=now,
        today=today,
        session=fast.in_session(conn, ME, today),
        work=work,
        make_context=make_context,
    )


def main(argv: list[str]) -> int:
    dry = "--dry-run" in argv
    rest = [a for a in argv if a != "--dry-run"]
    if not rest or not all(a.isdigit() for a in rest):
        print(USAGE, file=sys.stderr)
        return 2
    item_ids = sorted({int(a) for a in rest})
    client = PoliteClient(live_user_agent())
    if dry:
        for line in dry_run(client, item_ids):
            print(line)
        return 0
    conn = LeasedConnection(lambda: connect(fast.normalizer_url()))
    try:
        result = reread(conn, client, fast.raw_store(), item_ids)
    finally:
        conn.close()
    print(f"run {result.run_id} {SOURCE}: {result.status} {dict(result.counts)}")
    for error in result.errors:
        print(f"  {error['ref']}: {error['error']}")
    return 0 if result.status == "succeeded" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
