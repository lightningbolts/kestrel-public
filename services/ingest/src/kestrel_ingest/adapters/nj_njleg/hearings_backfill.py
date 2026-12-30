"""Read every New Jersey committee meeting the schedule API publishes (K-511).

    python -m kestrel_ingest.adapters.nj_njleg.hearings_backfill

The schedule API serves the current Legislature only: its Assembly and Senate lists hold every
meeting from the Legislature's first posted meeting (2026) to the newest posted one. The 2025
Legislature's schedule is not published through it (decision 0561 records this finding), so the
backfill starts at the current Legislature, the earliest session the source still publishes.

It writes the meetings and their posted agenda text as a backfill run: no events and no
deliveries (rule 5). It is resumable chamber by chamber through its cursor
(`nj-njleg:hearings-backfill`). Reading the lists twice writes nothing new (rule 4).

Every payload is stored raw before parsing (rule 3). Requests go through PoliteClient: robots.txt,
the rule 13 User-Agent, and one request a second per host.
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime
from typing import Any

from kestrel_ingest.adapters.nj_njleg import hearings as H
from kestrel_ingest.adapters.nj_njleg.hearings import NJ
from kestrel_ingest.adapters.nj_njleg.parse import SOURCE, TZ
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext, part_of
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

WANT = ("A", "S")


def _work(ctx: RunContext, *, limit: int | None) -> None:
    key = f"{SOURCE}:hearings-backfill"
    value = dict(load_cursor(ctx.conn, key, NJ).value)
    done: set[str] = set(value.get("done") or ())
    read = 0
    for house in WANT:
        if house in done or (limit is not None and read >= limit):
            continue
        part = H._get(ctx, house)
        if part is None:
            break
        raw_id = ctx.sink(
            RawObject(RawRef(SOURCE, f"schedules/{house}"), (part_of("schedules", part),))
        )["schedules"]
        try:
            meetings = H.keyed(ctx.conn, H.parse_schedules(part.body))
        except H.ShapeChanged as e:
            ctx.errors.append({"ref": f"schedules/{house}", "error": str(e)})
            break
        for meeting in meetings:
            H._commit(ctx, meeting, raw_id, live=False)
            ctx.counts["meetings"] += 1
        done.add(house)
        value["done"] = sorted(done)
        value["checked_at"] = ctx.now.isoformat()
        save_cursor(ctx.conn, key, NJ, Cursor(value))
        ctx.conn.commit()
        read += 1
    ctx.counts["houses"] += read


def run(
    conn: Any,
    client: Any,
    store: Any,
    *,
    now: datetime | None = None,
    limit: int | None = None,
) -> RunResult:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    session = fast.in_session(conn, NJ, today)
    return fast.run_cycle(
        conn,
        client,
        store,
        source=f"{SOURCE}-hearings-backfill",
        jurisdiction_id=NJ,
        kind="backfill",
        now=now,
        today=today,
        session=session,
        work=lambda ctx: _work(ctx, limit=limit),
    )


def main(argv: list[str]) -> int:
    if argv:
        print(__doc__, file=sys.stderr)
        return 2
    from kestrel_ingest.db import connect
    from kestrel_ingest.fast.live import normalizer_url, raw_store
    from kestrel_ingest.http import PoliteClient, live_user_agent

    conn = connect(normalizer_url())
    try:
        result = run(conn, PoliteClient(live_user_agent()), raw_store())
    finally:
        conn.close()
    print(f"run {result.run_id} {SOURCE}-hearings-backfill: {result.status} {dict(result.counts)}")
    for error in result.errors[:50]:
        print(f"  {error['ref']}: {error['error']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
