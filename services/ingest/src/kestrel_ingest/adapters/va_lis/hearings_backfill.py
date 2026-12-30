"""Read every Virginia committee meeting back to January 2025 (K-511).

    python -m kestrel_ingest.adapters.va_lis.hearings_backfill

The LIS schedule API takes a date window. This runner walks it in weekly windows from January
2025 to two months ahead, reads each docket the window names, and writes the meetings and their
agendas as a backfill run: no events and no deliveries (rule 5). It is resumable through its own
cursor (`va-lis:hearings-backfill`), which keeps the next window's first day.

Requests go through PoliteClient: robots.txt, the rule 13 User-Agent, and one request a second
per host. Every payload is stored raw before parsing (rule 3).
"""

from __future__ import annotations

import sys
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.va_lis import hearings as H
from kestrel_ingest.adapters.va_lis.parse import SOURCE, TZ, VA
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext, part_of
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

SINCE = date(2025, 1, 1)
WINDOW = 7


def _work(
    ctx: RunContext,
    *,
    start: date | None,
    end: date | None,
    window: int,
    limit_windows: int | None,
) -> None:
    key = f"{SOURCE}:hearings-backfill"
    value = dict(load_cursor(ctx.conn, key, VA).value)
    today = fast.local_today(ctx.now, TZ)
    last = end or (today + H.WINDOW)
    first = start or (date.fromisoformat(value["next"]) if value.get("next") else SINCE)
    done = 0
    while first <= last and (limit_windows is None or done < limit_windows):
        until = min(first + timedelta(days=window - 1), last)
        ref = f"schedules/{first.isoformat()}"
        part = H._get(ctx, H.schedules_url(first, until), ref)
        if part is None:
            break
        raw_id = ctx.sink(RawObject(RawRef(SOURCE, ref), (part_of("schedules", part),)))[
            "schedules"
        ]
        try:
            meetings, dockets = H.parse_schedules(part.body)
        except H.ShapeChanged as e:
            ctx.errors.append({"ref": ref, "error": str(e)})
            break
        for meeting in meetings:
            docket_id = dockets.get(meeting.source_key)
            if docket_id is not None:
                docket = H._get(ctx, H.dockets_url(docket_id), f"docket/{docket_id}")
                if docket is None:
                    continue
                docket_raw = ctx.sink(
                    RawObject(
                        RawRef(SOURCE, f"docket/{docket_id}"),
                        (part_of("docket", docket),),
                    )
                )["docket"]
                try:
                    meeting = H.parse_docket(docket.body, meeting)
                except H.ShapeChanged as e:
                    ctx.errors.append({"ref": f"docket/{docket_id}", "error": str(e)})
                    continue
                H._commit(ctx, meeting, docket_raw, live=False)
            else:
                H._commit(ctx, meeting, raw_id, live=False)
            ctx.counts["meetings"] += 1
        value["next"] = (until + timedelta(days=1)).isoformat()
        value["checked_at"] = ctx.now.isoformat()
        save_cursor(ctx.conn, key, VA, Cursor(value))
        ctx.conn.commit()
        first = until + timedelta(days=1)
        done += 1
    ctx.counts["windows"] += done


def run(
    conn: Any,
    client: Any,
    store: Any,
    *,
    now: datetime | None = None,
    start: date | None = None,
    end: date | None = None,
    window: int = WINDOW,
    limit_windows: int | None = None,
) -> RunResult:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    session = fast.in_session(conn, VA, today)
    return fast.run_cycle(
        conn,
        client,
        store,
        source=f"{SOURCE}-hearings-backfill",
        jurisdiction_id=VA,
        kind="backfill",
        now=now,
        today=today,
        session=session,
        work=lambda ctx: _work(
            ctx, start=start, end=end, window=window, limit_windows=limit_windows
        ),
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
