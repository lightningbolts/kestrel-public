"""The Senate LIS floor activity runner (K-151, decision 0244).

    python -m kestrel_ingest.adapters.us_senate_floor.live

LIS posts each legislative day's file the next morning (seen between 3:35 and 9:40 AM Eastern;
over a weekend, on Monday) and sometimes edits it later. Cron starts this runner every 15
minutes. Each start makes one conditional GET of each of the last `KEEP_DAYS` days' files
(`<MM_DD_YYYY>_Senate_Floor.xml`, Eastern), never today's, which is not posted until tomorrow.
A file already read answers 304 with no body when unchanged, and nothing is stored (rule 4). A
day not posted yet redirects to senate.gov's "file not found" page; that is counted and not
stored. A new or changed file is stored raw before it is parsed (rule 3).

Each Senate floor result on a bill Kestrel holds is a hint in `core.early_actions`
(`pipeline.early`), as the House Clerk's are (decision 0153): BILLSTATUS owns the bill's action
list, and when it carries the same action, `settle` confirms the hint with no second alert or
corrects it with one. When BILLSTATUS already has the action, the hint is stored settled and
sends nothing. LIS is the Senate's own record, so it also settles a pending press gallery hint
(decision 0152): a confirmation sends nothing, a difference one correction. A bill Kestrel lacks
is counted and skipped: BILLSTATUS brings it with its own alert.

The first run (no cursor) is a backfill: it writes hint rows and no events (rule 5).
"""

from __future__ import annotations

import hashlib
import sys
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.us_senate_floor.parse import (
    SOURCE,
    Hint,
    floor_url,
    hints,
    is_floor_file,
    parse_floor,
)
from kestrel_ingest.backfill.seed import US
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, Fetcher, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline import early
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.commit import Event, record_events
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor

TZ = "America/New_York"
# Days back read on every start: a Friday's file was posted the next Monday (decision 0244), and
# LIS edits a file a day or two after posting it.
KEEP_DAYS = 4


def _bill(cur: Any, hint: Hint) -> tuple[Any, str] | None:
    """The stored bill, locked for update until this run commits, as the other hint runners do:
    a BILLSTATUS commit locks the same row while it writes actions and settles hints."""
    cur.execute(
        "select b.id, b.identifier from core.bills b join core.sessions s on s.id = b.session_id"
        " where s.jurisdiction_id = %s and s.identifier = %s and b.bill_type = %s"
        " and b.base_number = %s for update of b",
        (US, str(hint.congress), hint.bill.bill_type, hint.bill.base_number),
    )
    row = cur.fetchone()
    return None if row is None else (row[0], row[1])


def apply_hints(
    conn: Any, found: list[Hint], raw_object_id: int | None, run_id: int, kind: RunKind
) -> dict[str, int]:
    """Write each hint's row and, on a live run, its event. One transaction."""
    counts = {"changed": 0, "events": 0, "unknown_bill": 0}
    cur = conn.cursor()
    for hint in found:
        bill = _bill(cur, hint)
        if bill is None:
            counts["unknown_bill"] += 1
            continue
        bill_id, identifier = bill
        row = early.HintRow(
            bill_id=bill_id,
            identifier=identifier,
            source=SOURCE,
            chamber_id="us-upper",
            acted_on=hint.acted_on,
            family=hint.family,
            prevailed=hint.prevailed,
            yeas=hint.yeas,
            nays=hint.nays,
            description=hint.description,
            source_ref=hint.unique_id,
        )
        counts["changed"] += 1
        news = early.record_hint(cur, row, raw_object_id, run_id, live=kind == "live")
        if news is not None:
            key, payload = news
            event = Event("action.added", key, hint.acted_on, payload)
            counts["events"] += record_events(cur, bill_id, [event], run_id)
    conn.commit()
    return counts


def _days(today: date) -> list[date]:
    """The last `KEEP_DAYS` days before today, oldest first."""
    return [today - timedelta(days=n) for n in range(KEEP_DAYS, 0, -1)]


def run_live(
    conn: Any, client: Fetcher, store: RawStore, *, now: datetime | None = None
) -> RunResult | None:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, SOURCE, US).value
    session = fast.in_session(conn, US, today)
    due = fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=False,
        checked_at=cursor.get("checked_at"),
        session=session,
        now=now,
        idle_every=idle_every("us-senate-floor"),
    )
    if not due:
        return None
    kind: RunKind = "live" if cursor else "backfill"
    held: dict[str, dict[str, Any]] = {k: dict(v) for k, v in (cursor.get("days") or {}).items()}

    def work(ctx: RunContext) -> None:
        for day in _days(today):
            url = floor_url(day)
            state = held.get(day.isoformat(), {})
            resp = ctx.client.get(
                url, etag=state.get("etag"), last_modified=state.get("last_modified")
            )
            if resp.status == 304:
                ctx.counts["unchanged"] += 1
                continue
            if resp.status == 404 or (resp.status == 200 and not is_floor_file(resp.body)):
                ctx.counts["no_file"] += 1  # not posted yet: the "file not found" page
                continue
            if resp.status != 200:
                raise fast.FetchFailed(f"{url}: HTTP {resp.status}")
            sha = hashlib.sha256(resp.body).hexdigest()
            fresh = {"etag": resp.etag, "last_modified": resp.last_modified}
            if sha == state.get("sha"):  # new validators on the same bytes: nothing to store
                held[day.isoformat()] = {**state, **{k: v for k, v in fresh.items() if v}}
                ctx.counts["unchanged"] += 1
                continue
            ids = ctx.sink(
                RawObject(RawRef(SOURCE, f"floor/{day:%Y%m%d}"), (fast.part_of("floor", resp),))
            )
            floor = parse_floor(resp.body)
            if floor.day != day:
                raise fast.FetchFailed(f"{url}: the file is for {floor.day}")
            for name, n in apply_hints(
                ctx.conn, hints(floor), ids["floor"], ctx.run_id, kind
            ).items():
                ctx.counts[name] += n
            ctx.counts["files_changed"] += 1
            held[day.isoformat()] = {"sha": sha, **{k: v for k, v in fresh.items() if v}}
        # Forget days past the window.
        oldest = _days(today)[0]
        for raw in [k for k in held if date.fromisoformat(k) < oldest]:
            held.pop(raw)
        save_cursor(ctx.conn, SOURCE, US, Cursor({"days": held, "checked_at": now.isoformat()}))

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=US,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
    )


class FloorProbe:
    """The cheap check of poll mode (K-762, decision 0726): a conditional GET of the newest floor
    file the runner reads, kept in memory. The run reads the last `KEEP_DAYS` days; the newest is
    the one LIS posts and edits, so the probe watches it and lets the safety sweep catch an edit
    to an older file. A file not posted yet (404, or the "file not found" page) is the missing
    state, so its per-request bytes are not a change; it becomes one when LIS publishes it."""

    def __init__(self, *, now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._now = now
        self.state = fast.SourceProbe()

    def __call__(self, client: Fetcher) -> bool:
        newest = fast.local_today(self._now(), TZ) - timedelta(days=1)
        return self.state.check(
            client, floor_url(newest), missing=lambda resp: not is_floor_file(resp.body)
        )


def main(argv: list[str]) -> int:
    return fast.main(
        argv,
        source=SOURCE,
        module="kestrel_ingest.adapters.us_senate_floor.live",
        run=lambda conn, client, store: run_live(conn, client, store),
        probe=FloorProbe(),
        jurisdiction_id=US,
        timezone=TZ,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
