"""Read every Connecticut Legislative Bulletin back to January 2025 (K-513, decision 0563).

    python -m kestrel_ingest.adapters.ct_cga.hearings_backfill

The General Assembly publishes one bulletin PDF for each session day. This runner walks the
weekdays from January 2025, reads each day's bulletin (a 404 is a day without one), and writes
its meetings as a backfill run: no events and no deliveries (rule 5). It is resumable through its
own cursor (`ct-cga:hearings-backfill`), which keeps the next weekday; reading a bulletin twice
writes nothing new (rule 4). Every payload is stored raw before it is parsed (rule 3); requests
go through PoliteClient with the rule 13 User-Agent.
"""

from __future__ import annotations

import sys
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.ct_cga import hearings as H
from kestrel_ingest.adapters.ct_cga.parse import CT, SOURCE, TZ
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

SINCE = date(2025, 1, 1)
KEY = f"{SOURCE}:hearings-backfill"


def _next_weekday(day: date) -> date:
    day += timedelta(days=1)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return day


def _work(
    ctx: RunContext,
    *,
    start: date | None,
    end: date | None,
    limit_days: int | None,
) -> None:
    value = dict(load_cursor(ctx.conn, KEY, CT).value)
    day = start or (date.fromisoformat(value["next"]) if value.get("next") else SINCE)
    while day.weekday() >= 5:
        day += timedelta(days=1)
    ceiling = end or ctx.today
    read = 0
    while day <= ceiling:
        if limit_days is not None and read >= limit_days:
            break
        meetings, raw_id = H._fetch_pdf(ctx, H.bulletin_url(day))
        for meeting in meetings:
            H._commit(ctx, meeting, raw_id, live=False)
            ctx.counts["meetings"] += 1
        value["next"] = _next_weekday(day).isoformat()
        value["checked_at"] = ctx.now.isoformat()
        save_cursor(ctx.conn, KEY, CT, Cursor(value))
        ctx.conn.commit()
        ctx.counts["days"] += 1
        day = _next_weekday(day)
        read += 1


def run(
    conn: Any,
    client: Any,
    store: Any,
    *,
    now: datetime | None = None,
    start: date | None = None,
    end: date | None = None,
    limit_days: int | None = None,
) -> RunResult:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    session = fast.in_session(conn, CT, today)
    return fast.run_cycle(
        conn,
        client,
        store,
        source=f"{SOURCE}-hearings-backfill",
        jurisdiction_id=CT,
        kind="backfill",
        now=now,
        today=today,
        session=session,
        work=lambda ctx: _work(ctx, start=start, end=end, limit_days=limit_days),
    )


def main(argv: list[str]) -> int:
    if argv:
        print(__doc__, file=sys.stderr)
        return 2
    return fast.main(
        argv,
        source=f"{SOURCE}-hearings-backfill",
        module="kestrel_ingest.adapters.ct_cga.hearings_backfill",
        run=lambda conn, client, store: run(conn, client, store),
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
