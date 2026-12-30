"""Read every Nebraska committee hearing back to January 2025 (K-515, decision 0565).

    python -m kestrel_ingest.adapters.ne_legislature.hearings_backfill

The Legislature's hearing schedule answers any date window with every hearing in it. This
runner reads it one `WINDOW_DAYS` window at a time from January 2025 and writes each hearing as
a backfill run: no events and no deliveries (rule 5). It is resumable through its own cursor
(`ne-legislature:hearings-backfill`), which keeps the next day to read; reading a window twice
writes nothing new (rule 4). Every payload is stored raw before it is parsed (rule 3); requests
go through PoliteClient with the rule 13 User-Agent and the site's 3 second crawl delay.
"""

from __future__ import annotations

import sys
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.ne_legislature import hearings as H
from kestrel_ingest.adapters.ne_legislature.parse import NE, SOURCE, TZ
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

SINCE = date(2025, 1, 1)
KEY = f"{SOURCE}:hearings-backfill"


def _work(
    ctx: RunContext,
    *,
    start: date | None,
    end: date | None,
    limit_windows: int | None,
    window_days: int,
) -> None:
    value = dict(load_cursor(ctx.conn, KEY, NE).value)
    floor = start or (date.fromisoformat(value["next"]) if value.get("next") else SINCE)
    ceiling = end or ctx.today
    read = 0
    while floor <= ceiling:
        if limit_windows is not None and read >= limit_windows:
            break
        window_end = min(floor + timedelta(days=window_days), ceiling)
        present, ok = H._read(ctx, floor, window_end, live=False)
        if not ok:
            break
        value["next"] = (window_end + timedelta(days=1)).isoformat()
        value["checked_at"] = ctx.now.isoformat()
        save_cursor(ctx.conn, KEY, NE, Cursor(value))
        ctx.conn.commit()
        ctx.counts["windows"] += 1
        ctx.counts["hearings_seen"] += len(present)
        floor = window_end + timedelta(days=1)
        read += 1


def run(
    conn: Any,
    client: Any,
    store: Any,
    *,
    now: datetime | None = None,
    start: date | None = None,
    end: date | None = None,
    limit_windows: int | None = None,
    window_days: int = H.WINDOW_DAYS,
) -> RunResult:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    session = fast.in_session(conn, NE, today)
    return fast.run_cycle(
        conn,
        client,
        store,
        source=f"{SOURCE}-hearings-backfill",
        jurisdiction_id=NE,
        kind="backfill",
        now=now,
        today=today,
        session=session,
        work=lambda ctx: _work(
            ctx,
            start=start,
            end=end,
            limit_windows=limit_windows,
            window_days=window_days,
        ),
    )


def main(argv: list[str]) -> int:
    if argv:
        print(__doc__, file=sys.stderr)
        return 2
    return fast.main(
        argv,
        source=f"{SOURCE}-hearings-backfill",
        module="kestrel_ingest.adapters.ne_legislature.hearings_backfill",
        run=lambda conn, client, store: run(conn, client, store),
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
