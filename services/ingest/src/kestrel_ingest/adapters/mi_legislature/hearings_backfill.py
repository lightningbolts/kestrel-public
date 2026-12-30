"""Read every Michigan committee meeting back to January 2025 (K-511).

    python -m kestrel_ingest.adapters.mi_legislature.hearings_backfill

The meeting ids are sequential; the calendar page gives the newest id still published. This
runner walks every id from the first January 2025 page to that one, reads each meeting page
once, and writes the meetings and their agendas through the shared committer as a backfill run:
no events and no deliveries (rule 5). An id with no page (400) is skipped.

It is resumable through its own cursor (`mi-legislature:hearings-backfill`), which keeps the
next id. Reading the same pages again writes nothing (rule 4). Requests go through PoliteClient:
robots.txt, the rule 13 User-Agent, and one request a second per host.

Every payload is stored raw before it is parsed (rule 3). Tests pass their own client, so
nothing here reaches the live site.
"""

from __future__ import annotations

import sys
from datetime import UTC, date, datetime
from typing import Any

from kestrel_ingest.adapters.mi_legislature import hearings as H
from kestrel_ingest.adapters.mi_legislature.live import ensure_mi, local_today
from kestrel_ingest.adapters.mi_legislature.parse import MI, TZ
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext, part_of
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.commit import commit_meeting
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

SINCE = date(2025, 1, 1)
CHUNK = 25


def _calendar(ctx: RunContext, value: dict[str, Any]) -> int:
    part = ctx.client.get(H.CALENDAR_URL)
    if part.status != 200:
        raise LookupError(f"committee calendar: HTTP {part.status}")
    ctx.sink(RawObject(RawRef(H.SOURCE, "calendar"), (part_of("calendar", part),)))
    found = H.parse_calendar(part.body)
    newest = max([*found, int(value.get("max_id") or 0)])
    value["max_id"] = newest
    return newest


def _work(ctx: RunContext, *, limit: int | None, first: int | None, last: int | None) -> None:
    value = dict(load_cursor(ctx.conn, f"{H.SOURCE}:hearings-backfill", MI).value)
    newest = _calendar(ctx, value)
    if last is not None:
        newest = min(newest, last)
    index = int(value.get("next_id") or H.FIRST_ID)
    if first is not None:
        index = first
    read = 0
    while index <= newest and (limit is None or read < limit):
        key = f"meeting/{index}"
        try:
            part = ctx.client.get(H.MEETING_URL.format(id=index))
        except Exception as e:
            ctx.errors.append({"ref": key, "error": f"{type(e).__name__}: {e}"})
            break
        read += 1
        if part.status == 400:
            index += 1
            continue
        if part.status != 200:
            ctx.errors.append({"ref": key, "error": f"HTTP {part.status}"})
            break
        ids = ctx.sink(RawObject(RawRef(H.SOURCE, key), (part_of("meeting", part),)))
        try:
            meeting = H.parse_meeting(part.body, index)
        except H.ShapeChanged as e:
            ctx.errors.append({"ref": key, "error": str(e)})
            index += 1
            continue
        index += 1
        if meeting.starts_at.date() < SINCE:
            continue
        ensure_mi(ctx.conn, meeting.session_identifier)
        counts = commit_meeting(
            ctx.conn.cursor(),
            meeting,
            jurisdiction_id=MI,
            timezone=TZ,
            source=H.SOURCE,
            raw_object_id=ids["meeting"] if "meeting" in ids else None,
            run_id=ctx.run_id,
            live=False,
        )
        for name, n in counts.items():
            ctx.counts[name] += n
        ctx.conn.commit()
        if index % CHUNK == 0:
            value["next_id"] = index
            value["checked_at"] = ctx.now.isoformat()
            save_cursor(ctx.conn, f"{H.SOURCE}:hearings-backfill", MI, Cursor(value))
            ctx.conn.commit()
    value["next_id"] = index
    value["max_id"] = max(newest, index)
    value["checked_at"] = ctx.now.isoformat()
    save_cursor(ctx.conn, f"{H.SOURCE}:hearings-backfill", MI, Cursor(value))
    ctx.conn.commit()


def run(
    conn: Any,
    client: Any,
    store: Any,
    *,
    now: datetime | None = None,
    limit: int | None = None,
    first: int | None = None,
    last: int | None = None,
) -> RunResult:
    now = now or datetime.now(UTC)
    today = local_today(now)
    session = fast.in_session(conn, MI, today)
    return fast.run_cycle(
        conn,
        client,
        store,
        source=f"{H.SOURCE}-hearings-backfill",
        jurisdiction_id=MI,
        kind="backfill",
        now=now,
        today=today,
        session=session,
        work=lambda ctx: _work(ctx, limit=limit, first=first, last=last),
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
    print(
        f"run {result.run_id} {H.SOURCE}-hearings-backfill: {result.status} {dict(result.counts)}"
    )
    for error in result.errors[:50]:
        print(f"  {error['ref']}: {error['error']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
