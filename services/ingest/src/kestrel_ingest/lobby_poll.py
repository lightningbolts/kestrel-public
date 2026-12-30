"""Lobbying within minutes: the 10-minute checks of LDA.gov and the Washington PDC (K-1041,
decision 0911).

    python -m kestrel_ingest.lobby_poll lda
    python -m kestrel_ingest.lobby_poll pdc

Each start asks its source one cheap question first, as the minute pollers' probes do
(`fast.live.SourceProbe`, decision 0726): a probe writes no run row, cursor or raw object, and
stores nothing (rule 4).

- LDA.gov: the first page of filings posted from the newest stored one's second on. The filter
  includes that second, so the filing already held comes back. One request.
- PDC: `max(:updated_at)` of the L-2 reports and of the L-1 registrations. Two requests. The L-3
  employer totals change daily and stay with the daily run.

When the probe finds nothing newer, and the source's last live run ended well, the start ends
there: it writes nothing anywhere, and its two indexed reads send back a few hundred bytes. The
daily run is the sweep that trusts no probe. Otherwise it runs the source's live read (never a
backfill: a source with no cursor yet is the daily job's), which writes only what changed, links
bills only for the reports it wrote, and records `lobbying.reported` for organizations that name a
bill for the first time in its session. When that run wrote rows, the place's rollup follows at once
(`min_hours=0`), so the public pages show the new report without waiting for the next daily pass.
A failed probe falls through to a run, so the failure is logged in ingest.runs for the health
check; the start after a failed run reads too, so the health check sees it recover.

The module sits outside `kestrel_ingest.lobbying`, so slot.sh puts it in the live lane, not the
catch-up lane, and no catch-up job holds it up. It shares its source's lock with the daily run
(`lobbying.source_lock`) for the length of its read, not its rollup, and gives way: it skips a
start while that run reads or waits to, so LDA.gov's 15 requests a minute hold across overlapping
runs and the daily job always gets its turn.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.parse import urlencode

from kestrel_ingest.backfill.seed import US
from kestrel_ingest.identity import WA
from kestrel_ingest.lobbying import lda, live, pdc, rollups, source_lock
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.runs import load_cursor

POLL_DATASETS = (pdc.EMPLOYMENTS, pdc.REPORTS)


def pdc_max_url(dataset: str) -> str:
    """The newest :updated_at of the rows a PDC live read reads."""
    query = {"$select": "max(:updated_at)"}
    if dataset == pdc.REPORTS:
        query["$where"] = "origin in(" + ",".join(f"'{o}'" for o in pdc.L2_ORIGINS) + ")"
    return f"{pdc.HOST}/resource/{dataset}.json?" + urlencode(query)


def _stamp(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def _last_run_read(cur: Any, adapter: str, jurisdiction: str) -> bool:
    """Whether the newest live run read its source. A failed one, or one cut off, is tried again."""
    cur.execute(
        "select status in ('succeeded', 'partial') from ingest.runs where kind = 'live'"
        " and adapter = %s and coalesce(jurisdiction_id, '') = %s"
        " order by started_at desc limit 1",
        (adapter, jurisdiction),
    )
    row = cur.fetchone()
    return bool(row and row[0])


def pdc_unchanged(client: Any, seen: dict[str, Any]) -> bool:
    """True when neither dataset has a row newer than the one stored. Any doubt is a change."""
    for dataset in POLL_DATASETS:
        try:
            resp = client.get(pdc_max_url(dataset))
        except Exception:  # noqa: BLE001 - the run that follows logs it
            return False
        if resp.status != 200:
            return False
        try:
            newest = _stamp((json.loads(resp.body) or [{}])[0].get("max_updated_at"))
        except (ValueError, AttributeError, IndexError):
            return False
        held = _stamp(seen.get(dataset))
        if newest is None or held is None or newest > held:
            return False
    return True


def lda_unchanged(client: Any, posted_through: datetime) -> bool:
    """True when LDA.gov lists no filing posted after the newest one stored.

    `filing_dt_posted_after` includes the second it names, so an idle source answers with the
    filings of that second, which are stored. Any doubt is a change: a row whose time cannot be
    read, or more rows than the page holds. A filing that appears later with that same second is
    not seen here; the next run finds it, the daily one at the latest, because each run reads from
    an hour (`lda.OVERLAP`) before the newest one stored."""
    try:
        resp = client.get(lda.posted_url(posted_through, 1))
    except Exception:  # noqa: BLE001
        return False
    if resp.status != 200:
        return False
    try:
        answer = json.loads(resp.body)
        count = int(answer["count"])
        if count == 0:
            return True
        posted = [datetime.fromisoformat(r["dt_posted"]) for r in answer["results"]]
        return count == len(posted) and all(at <= posted_through for at in posted)
    except (ValueError, TypeError, KeyError, AttributeError):
        return False


@dataclass(frozen=True)
class Poll:
    """What one start did, and the source to roll up when it wrote rows."""

    line: str
    rollup: tuple[str, str] | None = None


UNCHANGED = Poll("unchanged")
FIRST_LOAD = Poll("skipped: the first load is the daily job's")


def _done(run: Any, source: tuple[str, str], wrote: bool) -> Poll:
    line = f"run {run.id} {source[1]} ({run.kind}): {dict(run.counts)} errors={len(run.errors)}"
    return Poll(line, source if wrote else None)


def poll_pdc(conn: Any, client: Any, raw_store: Any) -> Poll:
    seen = dict(load_cursor(conn, pdc.SOURCE, WA).value.get("datasets", {}))
    if not all(d in seen for d in POLL_DATASETS):
        return FIRST_LOAD
    read = _last_run_read(conn.cursor(), pdc.SOURCE, WA)
    conn.commit()
    if read and pdc_unchanged(client, seen):
        return UNCHANGED
    run = live.run_once(conn, client, raw_store, datasets=POLL_DATASETS, full=False)
    return _done(run, (WA, pdc.SOURCE), live.wrote(run))


def poll_lda(conn: Any, client: Any, raw_store: Any) -> Poll:
    cursor = load_cursor(conn, lda.ADAPTER, US)
    through = _stamp(cursor.value.get("posted_through"))
    if through is None:
        return FIRST_LOAD
    read = _last_run_read(conn.cursor(), lda.ADAPTER, US)
    conn.commit()
    if read and lda_unchanged(client, through):
        return UNCHANGED
    run = lda.run_live(conn, client, raw_store, Cursor(cursor.value), daily=False)
    wrote = any(run.counts.get(k) for k in ("added", "changed", "links_written", "links_removed"))
    return _done(run, (US, lda.ADAPTER), wrote)


def main(argv: list[str]) -> int:
    if argv not in (["lda"], ["pdc"]):
        print("usage: python -m kestrel_ingest.lobby_poll lda|pdc", file=sys.stderr)
        return 2
    source = lda.ADAPTER if argv == ["lda"] else pdc.SOURCE
    with source_lock.held(source) as got:
        if not got:
            print(f"{source}: the daily run has the source; skipped", flush=True)
            return 0
        done = _poll(argv[0])
    if done is not UNCHANGED:
        print(done.line, flush=True)
    if done.rollup:  # the source is free: a rollup reads the database only
        rollups.refresh_quietly(source=done.rollup, min_hours=0)
    return 0


def _poll(which: str) -> Poll:
    from kestrel_ingest.backfill.db import connect
    from kestrel_ingest.backfill.rawstore import default_store
    from kestrel_ingest.http import PoliteClient, live_user_agent

    conn = connect()
    try:
        if which == "lda":
            client = PoliteClient(
                live_user_agent(), min_interval=lda.MIN_INTERVAL, accept="application/json"
            )
            return poll_lda(conn, client, default_store())
        return poll_pdc(conn, PoliteClient(live_user_agent()), default_store())
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
