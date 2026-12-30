"""Read every Wyoming committee meeting back to January 2025 (K-515, decision 0565).

    python -m kestrel_ingest.adapters.wy_wyoleg.hearings_backfill

The calendar API answers any date with every event around it. This runner reads one month at a
time from January 2025 and writes each committee meeting whose start falls in that month as a
backfill run: no events and no deliveries (rule 5). It is resumable through its own cursor
(`wy-wyoleg:hearings-backfill`), which keeps the next month; reading a month twice writes nothing
new (rule 4). Every payload is stored raw before it is parsed (rule 3); requests go through
PoliteClient with the rule 13 User-Agent.
"""

from __future__ import annotations

import sys
from datetime import UTC, date, datetime
from typing import Any

from kestrel_ingest.adapters.wy_wyoleg import hearings as H
from kestrel_ingest.adapters.wy_wyoleg.parse import SOURCE, TZ, WY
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
    probe_day: int,
) -> None:
    value = dict(load_cursor(ctx.conn, KEY, WY).value)
    floor = start or (date.fromisoformat(value["next"]) if value.get("next") else SINCE)
    floor = _month_start(floor)
    ceiling = end or ctx.today
    read = 0
    while floor <= ceiling:
        if limit_months is not None and read >= limit_months:
            break
        probe = floor.replace(day=min(probe_day, 28))
        _, ok = H._read(ctx, probe, live=False, month=(floor.year, floor.month))
        if not ok:
            break
        value["next"] = _next_month(floor).isoformat()
        value["checked_at"] = ctx.now.isoformat()
        save_cursor(ctx.conn, KEY, WY, Cursor(value))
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
    probe_day: int = 1,
) -> RunResult:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    session = fast.in_session(conn, WY, today)
    return fast.run_cycle(
        conn,
        client,
        store,
        source=f"{SOURCE}-hearings-backfill",
        jurisdiction_id=WY,
        kind="backfill",
        now=now,
        today=today,
        session=session,
        work=lambda ctx: _work(
            ctx,
            start=start,
            end=end,
            limit_months=limit_months,
            probe_day=probe_day,
        ),
    )


def main(argv: list[str]) -> int:
    if argv:
        print(__doc__, file=sys.stderr)
        return 2
    return fast.main(
        argv,
        source=f"{SOURCE}-hearings-backfill",
        module="kestrel_ingest.adapters.wy_wyoleg.hearings_backfill",
        run=lambda conn, client, store: run(conn, client, store),
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
