"""Read every Minnesota Senate committee meeting back to January 2025 (K-511).

    python -m kestrel_ingest.adapters.mn_legislature.hearings_backfill

The Senate's `allDates` list names every day it has posted a meeting, back to 2015. This runner
walks the days from January 2025, reads each day's meetings, and writes them as a backfill run:
no events and no deliveries (rule 5). It also reads the House's currently posted list once; the
House keeps no archive of past committee meetings, so that is all the House source publishes
(decision 0561).

It is resumable through its own cursor (`mn-legislature:hearings-backfill`), which keeps the
next day. Reading a day twice writes nothing new (rule 4). Every payload is stored raw before
parsing (rule 3); requests go through PoliteClient with the rule 13 User-Agent.
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.mn_legislature import hearings as H
from kestrel_ingest.adapters.mn_legislature.live import MN
from kestrel_ingest.adapters.mn_legislature.parse import SOURCE, TZ
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext, part_of
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

SINCE = "2025-01-01"


def parse_dates(body: bytes) -> list[date]:
    try:
        data = json.loads(body)
    except ValueError as e:
        raise H.ShapeChanged(f"Senate date list is not JSON: {e}") from e
    rows = data.get("events") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise H.ShapeChanged("Senate date list without events")
    out: list[date] = []
    for row in rows:
        try:
            out.append(date.fromisoformat(str(row["hearing_start"])[:10]))
        except (KeyError, TypeError, ValueError) as e:
            raise H.ShapeChanged(f"Senate date row changed shape: {e}") from e
    return out


def _work(
    ctx: RunContext,
    *,
    start: date | None,
    end: date | None,
    limit_days: int | None,
) -> None:
    key = f"{SOURCE}:hearings-backfill"
    value = dict(load_cursor(ctx.conn, key, MN).value)
    part = H._get(ctx, H.dates_url(), "schedule/allDates")
    if part is None:
        return
    ctx.sink(RawObject(RawRef(SOURCE, "schedule/allDates"), (part_of("dates", part),)))
    try:
        dates = parse_dates(part.body)
    except H.ShapeChanged as e:
        ctx.errors.append({"ref": "schedule/allDates", "error": str(e)})
        return
    floor = start or (date.fromisoformat(value["next"]) if value.get("next") else date(2025, 1, 1))
    ceiling = end or date.max
    days = sorted(d for d in dates if floor <= d <= ceiling)
    read = 0
    for day in days:
        if limit_days is not None and read >= limit_days:
            break
        url = H.daily_url(day)
        ref = f"schedule/{day.isoformat()}"
        part = H._get(ctx, url, ref)
        if part is None:
            break
        raw_id = ctx.sink(RawObject(RawRef(SOURCE, ref), (part_of("daily", part),)))["daily"]
        try:
            meetings = H.parse_senate(part.body)
        except H.ShapeChanged as e:
            ctx.errors.append({"ref": ref, "error": str(e)})
            break
        for meeting in meetings:
            H._commit(ctx, meeting, raw_id, live=False)
            ctx.counts["meetings"] += 1
        value["next"] = (day + timedelta(days=1)).isoformat()
        value["checked_at"] = ctx.now.isoformat()
        save_cursor(ctx.conn, key, MN, Cursor(value))
        ctx.conn.commit()
        read += 1
    if not value.get("house"):
        present, _ = H._read(
            ctx,
            f"{SOURCE}:hearings-house",
            H.HOUSE,
            "schedule/house-all",
            H.parse_house,
            live=False,
            force=False,
        )
        value["house"] = True
        save_cursor(ctx.conn, key, MN, Cursor(value))
        ctx.conn.commit()
        ctx.counts["house_meetings"] += len(present)
    ctx.counts["days"] += read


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
    session = fast.in_session(conn, MN, today)
    return fast.run_cycle(
        conn,
        client,
        store,
        source=f"{SOURCE}-hearings-backfill",
        jurisdiction_id=MN,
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
