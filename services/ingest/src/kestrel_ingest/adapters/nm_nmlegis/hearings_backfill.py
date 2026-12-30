"""Read every New Mexico committee hearing back to January 2025 (K-515, decision 0565).

    python -m kestrel_ingest.adapters.nm_nmlegis.hearings_backfill

The session archive lists each day's House and Senate schedule of committee hearings. This
runner walks every schedule from the 2025 session to the current one and writes each meeting as
a backfill run: no events and no deliveries (rule 5). It is resumable through its own cursor
(`nm-nmlegis:hearings-backfill`), which keeps the year, the schedule list and the next index;
reading a schedule twice writes nothing new (rule 4). Every payload is stored raw before it is
parsed (rule 3); requests go through PoliteClient with the rule 13 User-Agent.
"""

from __future__ import annotations

import sys
from datetime import UTC, date, datetime
from typing import Any

from kestrel_ingest.adapters.nm_nmlegis import hearings as H
from kestrel_ingest.adapters.nm_nmlegis.listing import NM, SOURCE, TZ
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import RunContext
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

KEY = f"{SOURCE}:hearings-backfill"


def _schedules(links: dict[date, dict[str, str]]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    for day in sorted(links):
        for chamber, url in sorted(links[day].items()):
            out.append({"chamber": chamber, "url": url, "day": day.isoformat()})
    return out


def _work(
    ctx: RunContext,
    *,
    start_year: int | None,
    end_year: int | None,
    limit_pdfs: int | None,
) -> None:
    value = dict(load_cursor(ctx.conn, KEY, NM).value)
    year = int(value.get("year") or start_year or H.SINCE)
    target = end_year or ctx.today.year
    urls: list[dict[str, str]] = list(value.get("urls") or [])
    index = int(value.get("index") or 0)
    read = 0
    while year <= target:
        if not urls:
            links = H._archive(ctx, year)
            if links is None:
                break
            urls = _schedules(links)
            index = 0
            if not urls:
                year += 1
                continue
            value["year"], value["urls"], value["index"] = year, urls, index
            save_cursor(ctx.conn, KEY, NM, Cursor(value))
            ctx.conn.commit()
        while index < len(urls):
            if limit_pdfs is not None and read >= limit_pdfs:
                value["year"], value["urls"], value["index"] = year, urls, index
                value["checked_at"] = ctx.now.isoformat()
                save_cursor(ctx.conn, KEY, NM, Cursor(value))
                ctx.conn.commit()
                return
            one = urls[index]
            found, ok = H._read_schedule(
                ctx,
                one["chamber"],
                one["url"],
                date.fromisoformat(one["day"]),
                live=False,
            )
            if not ok:
                value["year"], value["urls"], value["index"] = year, urls, index
                value["checked_at"] = ctx.now.isoformat()
                save_cursor(ctx.conn, KEY, NM, Cursor(value))
                ctx.conn.commit()
                return
            index += 1
            ctx.counts["schedules"] += 1
            ctx.counts["hearings_seen"] += len(found)
            read += 1
        year += 1
        urls, index = [], 0
        value["year"], value["urls"], value["index"] = year, urls, index
        value["checked_at"] = ctx.now.isoformat()
        save_cursor(ctx.conn, KEY, NM, Cursor(value))
        ctx.conn.commit()


def run(
    conn: Any,
    client: Any,
    store: Any,
    *,
    now: datetime | None = None,
    start_year: int | None = None,
    end_year: int | None = None,
    limit_pdfs: int | None = None,
) -> RunResult:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    session = fast.in_session(conn, NM, today)
    return fast.run_cycle(
        conn,
        client,
        store,
        source=f"{SOURCE}-hearings-backfill",
        jurisdiction_id=NM,
        kind="backfill",
        now=now,
        today=today,
        session=session,
        work=lambda ctx: _work(
            ctx, start_year=start_year, end_year=end_year, limit_pdfs=limit_pdfs
        ),
    )


def main(argv: list[str]) -> int:
    if argv:
        print(__doc__, file=sys.stderr)
        return 2
    return fast.main(
        argv,
        source=f"{SOURCE}-hearings-backfill",
        module="kestrel_ingest.adapters.nm_nmlegis.hearings_backfill",
        run=lambda conn, client, store: run(conn, client, store),
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
