"""The Senate press gallery hint runner (K-151, decision 0152).

    python -m kestrel_ingest.adapters.us_senate_press.live

Cron starts it every 5 minutes. Each start reads one list: the two floor logs the Senate
Periodical Press Gallery edited last. The list is stored raw before it is parsed (rule 3) only
when its bytes changed, so a quiet poll writes only the run log (rule 4). Each post whose
`modified_gmt` moved is read again in full: a result line already sent is not sent again, a new
line is, and a changed outcome is (decision 0152).

A hint names a bill Kestrel already holds from BILLSTATUS. A bill Kestrel lacks is counted and
skipped: the official record brings it, with its own alert.

The first run (no cursor) is a backfill: it writes the hint rows and no events (rule 5).
"""

from __future__ import annotations

import hashlib
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from kestrel_ingest.adapters.us_senate_press.parse import (
    LIST_URL,
    SOURCE,
    Hint,
    hints,
    parse_posts,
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


def _bill(cur: Any, hint: Hint) -> tuple[Any, str] | None:
    """The stored bill, locked for update until this run commits. A BILLSTATUS commit locks the
    same row while it writes actions and settles hints, so the two never miss each other's
    uncommitted rows and alert twice."""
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
            source_ref=str(hint.post_id),
        )
        counts["changed"] += 1
        news = early.record_hint(cur, row, raw_object_id, run_id, live=kind == "live")
        if news is not None:
            key, payload = news
            event = Event("action.added", key, hint.acted_on, payload)
            counts["events"] += record_events(cur, bill_id, [event], run_id)
    conn.commit()
    return counts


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
        idle_every=idle_every("us-senate-press"),
    )
    if not due:
        return None
    kind: RunKind = "live" if cursor else "backfill"
    seen: dict[str, str] = dict(cursor.get("posts") or {})

    def work(ctx: RunContext) -> None:
        part = fast.get_part(ctx.client, "list", LIST_URL)
        sha = hashlib.sha256(part.body).hexdigest()
        if sha != cursor.get("sha"):
            ids = ctx.sink(RawObject(RawRef(SOURCE, "floor-logs"), (part,)))
            changed = [p for p in parse_posts(part.body) if seen.get(str(p.id)) != p.modified_gmt]
            found = [h for p in changed for h in hints(p)]
            for name, n in apply_hints(ctx.conn, found, ids["list"], ctx.run_id, kind).items():
                ctx.counts[name] += n
            ctx.counts["posts_changed"] += len(changed)
            for p in changed:
                seen[str(p.id)] = p.modified_gmt
        # Keep the last 20 posts' times; older posts are no longer in the list.
        recent = dict(sorted(seen.items(), key=lambda kv: kv[1])[-20:])
        save_cursor(
            ctx.conn,
            SOURCE,
            US,
            Cursor({"sha": sha, "posts": recent, "checked_at": now.isoformat()}),
        )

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


class PostsProbe:
    """The cheap check of poll mode (K-762, decision 0726): a conditional GET of the two latest
    floor-log posts, the runner's change list. The list carries no per-request timestamp, so an
    unchanged answer costs a 304 when the gallery sends validators and otherwise the same bytes
    are not a change."""

    def __init__(self, *, now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._now = now
        self.state = fast.SourceProbe()

    def __call__(self, client: Fetcher) -> bool:
        return self.state.check(client, LIST_URL)


def main(argv: list[str]) -> int:
    return fast.main(
        argv,
        source=SOURCE,
        module="kestrel_ingest.adapters.us_senate_press.live",
        run=lambda conn, client, store: run_live(conn, client, store),
        probe=PostsProbe(),
        jurisdiction_id=US,
        timezone=TZ,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
