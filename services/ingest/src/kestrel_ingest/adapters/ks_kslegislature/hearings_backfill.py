"""Read every Kansas committee hearing back to January 2025 (K-513, decision 0563).

    python -m kestrel_ingest.adapters.ks_kslegislature.hearings_backfill

The KLISS API's `hearings/` list answers one biennium in pages of 500, newest first. This runner
walks every page of every biennium from `b2025_26` to the current one and writes each meeting as a
backfill run: no events and no deliveries (rule 5). It is resumable through its own cursor
(`ks-kslegislature:hearings-backfill`), which keeps the biennium and the next offset; reading a
page twice writes nothing new (rule 4). Every payload is stored raw before it is parsed (rule 3);
requests go through PoliteClient with the rule 13 User-Agent.
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, date, datetime
from typing import Any

from kestrel_ingest.adapters.ks_kslegislature import hearings as H
from kestrel_ingest.adapters.ks_kslegislature import parse as P
from kestrel_ingest.adapters.ks_kslegislature.parse import KS, SOURCE, TZ
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

KEY = f"{SOURCE}:hearings-backfill"


def _work(
    ctx: RunContext,
    *,
    end: date | None,
    limit_pages: int | None,
    page: int,
) -> None:
    H.forget_memo(ctx.conn)  # the live step's memo does not know what the backfill writes (0975)
    value = dict(load_cursor(ctx.conn, KEY, KS).value)
    biennium = str(value.get("biennium") or H.FIRST_BIENNIUM)
    offset = int(value.get("offset") or 0)
    target = P.biennium_of(end or ctx.today)
    pages = 0
    while biennium <= target:
        rows, nxt, raw_id = H._get(ctx, biennium, offset, page)
        if not rows and nxt is None:
            break
        try:
            meetings = H.parse(json.dumps({"results": rows}).encode(), biennium)
        except H.ShapeChanged as e:
            ctx.errors.append({"ref": f"hearings/{biennium}/{offset}", "error": str(e)})
            break
        for meeting in meetings:
            H._commit(ctx, meeting, raw_id, live=False)
            ctx.counts["meetings"] += 1
        H.forget_memo(ctx.conn)  # a live run between two pages may have saved a new one
        if nxt is None:
            biennium = H.next_biennium(biennium)
            offset = 0
        else:
            offset = nxt
        value["biennium"] = biennium
        value["offset"] = offset
        value["checked_at"] = ctx.now.isoformat()
        save_cursor(ctx.conn, KEY, KS, Cursor(value))
        ctx.conn.commit()
        pages += 1
        if limit_pages is not None and pages >= limit_pages:
            break


def run(
    conn: Any,
    client: Any,
    store: Any,
    *,
    now: datetime | None = None,
    end: date | None = None,
    limit_pages: int | None = None,
    page: int = H.PAGE,
) -> RunResult:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    session = fast.in_session(conn, KS, today)
    return fast.run_cycle(
        conn,
        client,
        store,
        source=f"{SOURCE}-hearings-backfill",
        jurisdiction_id=KS,
        kind="backfill",
        now=now,
        today=today,
        session=session,
        work=lambda ctx: _work(ctx, end=end, limit_pages=limit_pages, page=page),
    )


def main(argv: list[str]) -> int:
    if argv:
        print(__doc__, file=sys.stderr)
        return 2
    return fast.main(
        argv,
        source=f"{SOURCE}-hearings-backfill",
        module="kestrel_ingest.adapters.ks_kslegislature.hearings_backfill",
        run=lambda conn, client, store: run(conn, client, store),
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
