"""Read every Iowa committee meeting back to January 2025 (K-513, decision 0563).

    python -m kestrel_ingest.adapters.ia_legis.hearings_backfill

The Legislature's meeting list answers any date window with every meeting in it. This runner
reads it one month at a time for the House and the Senate, from January 2025, and writes each
meeting as a backfill run: no events and no deliveries (rule 5). It is resumable through its own
cursor (`ia-legis:hearings-backfill`), which keeps the next month; reading a month twice writes
nothing new (rule 4). Every payload is stored raw before it is parsed (rule 3); requests go
through PoliteClient with the rule 13 User-Agent.
"""

from __future__ import annotations

import sys
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.ia_legis import hearings as H
from kestrel_ingest.adapters.ia_legis.parse import IA, SOURCE, TZ
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

SINCE = date(2025, 1, 1)
KEY = f"{SOURCE}:hearings-backfill"


def _month_start(day: date) -> date:
    return day.replace(day=1)


def _next_month(day: date) -> date:
    return date(day.year + (day.month == 12), day.month % 12 + 1, 1)


def _work(
    ctx: RunContext,
    *,
    start: date | None,
    end: date | None,
    limit_months: int | None,
) -> None:
    value = dict(load_cursor(ctx.conn, KEY, IA).value)
    floor = start or (date.fromisoformat(value["next"]) if value.get("next") else SINCE)
    floor = _month_start(floor)
    ceiling = end or ctx.today
    read = 0
    while floor <= ceiling:
        if limit_months is not None and read >= limit_months:
            break
        month_end = _next_month(floor) - timedelta(days=1)
        window_end = min(month_end, ceiling)
        complete = True
        for chamber in H.CHAMBERS:
            _, ok = H._read(ctx, chamber, floor, window_end, live=False)
            complete = complete and ok
        if not complete:
            break
        value["next"] = _next_month(floor).isoformat()
        value["checked_at"] = ctx.now.isoformat()
        save_cursor(ctx.conn, KEY, IA, Cursor(value))
        ctx.conn.commit()
        ctx.counts["months"] += 1
        floor = _next_month(floor)
        read += 1


def run(
    conn: Any,
    client: Any,
    store: Any,
    *,
    now: datetime | None = None,
    start: date | None = None,
    end: date | None = None,
    limit_months: int | None = None,
) -> RunResult:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    session = fast.in_session(conn, IA, today)
    return fast.run_cycle(
        conn,
        client,
        store,
        source=f"{SOURCE}-hearings-backfill",
        jurisdiction_id=IA,
        kind="backfill",
        now=now,
        today=today,
        session=session,
        work=lambda ctx: _work(ctx, start=start, end=end, limit_months=limit_months),
    )


def main(argv: list[str]) -> int:
    if argv:
        print(__doc__, file=sys.stderr)
        return 2
    return fast.main(
        argv,
        source=f"{SOURCE}-hearings-backfill",
        module="kestrel_ingest.adapters.ia_legis.hearings_backfill",
        run=lambda conn, client, store: run(conn, client, store),
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
