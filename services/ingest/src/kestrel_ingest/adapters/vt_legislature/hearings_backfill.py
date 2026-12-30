"""Read every Vermont committee meeting back to January 2025 (K-515, decision 0565).

    python -m kestrel_ingest.adapters.vt_legislature.hearings_backfill

The General Assembly's committee pages answer one committee's meeting history as JSON. This runner
walks every committee of the current biennium and writes each meeting as a backfill run: no events
and no deliveries (rule 5). It is resumable through its own cursor
(`vt-legislature:hearings-backfill`), which keeps the year and the next committee index; reading
a committee twice writes nothing new (rule 4). Every payload is stored raw before it is parsed
(rule 3); requests go through PoliteClient with the rule 13 User-Agent and the site's 30 second
Crawl-delay.
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime
from typing import Any

from kestrel_ingest.adapters.vt_legislature import hearings as H
from kestrel_ingest.adapters.vt_legislature.parse import TZ
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext, part_of
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

KEY = f"{H.SOURCE}:hearings-backfill"


def _work(ctx: RunContext, *, limit_committees: int | None) -> None:
    value = dict(load_cursor(ctx.conn, KEY, H.VT).value)
    year = int(value.get("year") or H.site_year(ctx.today))
    index = int(value.get("index") or 0)
    listing = None
    if not value.get("committees") or int(value.get("committees_year") or 0) != year:
        url = H.list_url(year)
        try:
            part = ctx.client.get(url)
        except Exception as e:
            ctx.errors.append({"ref": f"committees/{year}", "error": f"{type(e).__name__}: {e}"})
            return
        if part.status != 200:
            ctx.errors.append({"ref": f"committees/{year}", "error": f"HTTP {part.status}"})
            return
        ctx.sink(RawObject(RawRef(H.SOURCE, f"committees/{year}"), (part_of("committees", part),)))
        try:
            listing = H.committee_ids(part.body)
        except H.ShapeChanged as e:
            ctx.errors.append({"ref": f"committees/{year}", "error": str(e)})
            return
        value["committees"] = [c[0] for c in listing]
        value["committees_year"] = year
        value["index"] = index = 0
        save_cursor(ctx.conn, KEY, H.VT, Cursor(value))
        ctx.conn.commit()
    committees = [str(c) for c in value.get("committees") or []]
    read = 0
    while index < len(committees):
        if limit_committees is not None and read >= limit_committees:
            break
        _, ok = H._read_committee(ctx, year, committees[index], live=False)
        if not ok:
            break
        index += 1
        read += 1
        value["year"], value["index"] = year, index
        value["checked_at"] = ctx.now.isoformat()
        save_cursor(ctx.conn, KEY, H.VT, Cursor(value))
        ctx.conn.commit()
        ctx.counts["committees"] += 1


def run(
    conn: Any,
    client: Any,
    store: Any,
    *,
    now: datetime | None = None,
    limit_committees: int | None = None,
) -> RunResult:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    session = fast.in_session(conn, H.VT, today)
    return fast.run_cycle(
        conn,
        client,
        store,
        source=f"{H.SOURCE}-hearings-backfill",
        jurisdiction_id=H.VT,
        kind="backfill",
        now=now,
        today=today,
        session=session,
        work=lambda ctx: _work(ctx, limit_committees=limit_committees),
    )


def main(argv: list[str]) -> int:
    if argv:
        print(__doc__, file=sys.stderr)
        return 2
    return fast.main(
        argv,
        source=f"{H.SOURCE}-hearings-backfill",
        module="kestrel_ingest.adapters.vt_legislature.hearings_backfill",
        run=lambda conn, client, store: run(conn, client, store),
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
