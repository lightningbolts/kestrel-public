"""Read every North Carolina committee meeting back to January 2025 (K-511).

    python -m kestrel_ingest.adapters.nc_ncleg.hearings_backfill

The Legislative Calendar keeps one page per month. This runner reads them from January 2025 to
the current month, one request a month, and writes every committee meeting and its agenda as a
backfill run: no events and no deliveries (rule 5). It is resumable through its own cursor
(`nc-ncleg:hearings-backfill`), which keeps the next month; a finished month is never read again
unless a later run is asked for it. Reading a page twice writes nothing new (rule 4).

Requests go through PoliteClient: robots.txt (a two-second Crawl-delay), the rule 13
User-Agent, and one request at a time. Every payload is stored raw before parsing (rule 3).
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime
from typing import Any

from kestrel_ingest.adapters.nc_ncleg import hearings as H
from kestrel_ingest.adapters.nc_ncleg.parse import NC, SOURCE, TZ
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext, part_of
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

SINCE = (2025, 1)


def _months(start: tuple[int, int], end: tuple[int, int]) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    year, month = start
    while (year, month) <= end:
        out.append((year, month))
        month += 1
        if month == 13:
            year, month = year + 1, 1
    return out


def _work(
    ctx: RunContext,
    *,
    limit_months: int | None,
    start: tuple[int, int] | None,
    end: tuple[int, int] | None,
) -> None:
    key = f"{SOURCE}:hearings-backfill"
    value = dict(load_cursor(ctx.conn, key, NC).value)
    today = fast.local_today(ctx.now, TZ)
    last = end or (today.year, today.month)
    first = start or tuple(value.get("next") or SINCE)
    months = _months((int(first[0]), int(first[1])), last)
    if limit_months is not None:
        months = months[:limit_months]
    for year, month in months:
        url = H.month_url(month, year)
        ref = f"calendar/{year}-{month:02d}"
        try:
            part = ctx.client.get(url)
        except Exception as e:
            ctx.errors.append({"ref": ref, "error": f"{type(e).__name__}: {e}"})
            break
        if part.status != 200:
            ctx.errors.append({"ref": ref, "error": f"HTTP {part.status}"})
            break
        raw_id = ctx.sink(RawObject(RawRef(SOURCE, ref), (part_of("calendar", part),)))["calendar"]
        try:
            meetings = H.parse_calendar(part.body)
        except H.ShapeChanged as e:
            ctx.errors.append({"ref": ref, "error": str(e)})
            break
        for meeting in meetings:
            from kestrel_ingest.adapters.nc_ncleg.live import ensure_nc

            ensure_nc(ctx.conn, int(meeting.session_identifier))
            H._commit(ctx, meeting, raw_id, live=False)
            ctx.counts["meetings"] += 1
        next_year, next_month = (year + 1, 1) if month == 12 else (year, month + 1)
        value["next"] = [next_year, next_month]
        value["checked_at"] = ctx.now.isoformat()
        save_cursor(ctx.conn, key, NC, Cursor(value))
        ctx.conn.commit()
    ctx.counts["months"] += len(months)


def run(
    conn: Any,
    client: Any,
    store: Any,
    *,
    now: datetime | None = None,
    limit_months: int | None = None,
    start: tuple[int, int] | None = None,
    end: tuple[int, int] | None = None,
) -> RunResult:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    session = fast.in_session(conn, NC, today)
    return fast.run_cycle(
        conn,
        client,
        store,
        source=f"{SOURCE}-hearings-backfill",
        jurisdiction_id=NC,
        kind="backfill",
        now=now,
        today=today,
        session=session,
        work=lambda ctx: _work(ctx, limit_months=limit_months, start=start, end=end),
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
