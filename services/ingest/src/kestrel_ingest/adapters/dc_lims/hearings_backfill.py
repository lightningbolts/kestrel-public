"""Read every DC Council hearing back to January 2025 (K-516, decision 0566).

    python -m kestrel_ingest.adapters.dc_lims.hearings_backfill

The Council's events API answers any date window, so this runner reads it one month at a time
from January 2025. Each meeting is written as a backfill run: no events and no deliveries (rule
5). Its cursor keeps the next month, so a restart resumes where it stopped; reading a month
twice writes nothing new (rule 4). Every payload is stored raw before it is parsed (rule 3).
"""

from __future__ import annotations

import sys
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.dc_lims import hearings as H
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

SINCE = H.SINCE
KEY = f"{H.SOURCE}:hearings-backfill"


def _next_month(day: date) -> date:
    return date(day.year + (day.month == 12), day.month % 12 + 1, 1)


def _month(ctx: RunContext, start: date, end: date) -> bool:
    page = 1
    total = 1
    while page <= total and page <= 40:
        try:
            meetings, total = H._page(ctx, start, end, page, pages=None, live=False)
        except H.ShapeChanged as e:
            ctx.errors.append({"ref": f"events/{start}:{end}/{page}", "error": str(e)})
            return False
        ctx.counts["meetings"] += len(meetings)
        page += 1
    if page <= total:
        ctx.errors.append(
            {"ref": f"events/{start}:{end}", "error": f"more than 40 pages (total {total})"}
        )
        return False
    return True


def _work(
    ctx: RunContext,
    *,
    start: date | None,
    end: date | None,
    limit: int | None,
) -> None:
    value = dict(load_cursor(ctx.conn, KEY, H.JURISDICTION).value)
    month = date.fromisoformat(str(value["next"])) if value.get("next") else (start or SINCE)
    ceiling = date.fromisoformat(str(value["end"])) if value.get("end") else (end or ctx.today)
    done = 0
    while month <= ceiling:
        if limit is not None and done >= limit:
            break
        month_end = _month_end(month)
        window_end = min(month_end, ceiling)
        if not _month(ctx, month, window_end):
            break
        month = _next_month(month)
        value.update(
            next=month.isoformat(), end=ceiling.isoformat(), checked_at=ctx.now.isoformat()
        )
        save_cursor(ctx.conn, KEY, H.JURISDICTION, Cursor(value))
        ctx.conn.commit()
        done += 1
    value.update(next=month.isoformat(), end=ceiling.isoformat(), checked_at=ctx.now.isoformat())
    save_cursor(ctx.conn, KEY, H.JURISDICTION, Cursor(value))
    ctx.conn.commit()


def _month_end(day: date) -> date:
    following = _next_month(day)
    return date(following.year, following.month, 1) - timedelta(days=1)


def run(
    conn: Any,
    client: Any,
    store: Any,
    *,
    now: datetime | None = None,
    start: date | None = None,
    end: date | None = None,
    limit: int | None = None,
) -> RunResult:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, H.TZ)
    session = fast.in_session(conn, H.JURISDICTION, today)
    return fast.run_cycle(
        conn,
        client,
        store,
        source=KEY,
        jurisdiction_id=H.JURISDICTION,
        kind="backfill",
        now=now,
        today=today,
        session=session,
        work=lambda ctx: _work(ctx, start=start, end=end, limit=limit),
    )


def main(argv: list[str]) -> int:
    if argv:
        print(__doc__, file=sys.stderr)
        return 2
    return fast.main(
        argv,
        source=KEY,
        module="kestrel_ingest.adapters.dc_lims.hearings_backfill",
        run=lambda conn, client, store: run(conn, client, store),
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
