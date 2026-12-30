"""Vermont milestones from the Bills Passed lists (K-156, decision 0246).

    python -m kestrel_ingest.adapters.vt_legislature.milestones

Each start reads the biennium's two Bills Passed lists, `/bill/loadBillsPassed/<year>/house` and
`/senate` (`passed`), at the site's 30 second `Crawl-delay`: robots.txt and two lists, about a
minute. A list whose bytes are the ones last read is not stored (rule 4). A changed list is stored
raw before it is parsed (rule 3).

Each row on a bill Kestrel holds is a hint in `core.early_actions` (`pipeline.early`): the bill
passed that chamber that day. A new hint writes one `action.added` event, naming the Bills Passed
list as its source. When Open States later brings the chamber's passage action (classified
`passage`, same chamber and day), `settle` confirms the hint with no second alert. A bill Kestrel
lacks is counted and skipped: Open States brings it with its own alert.

Rule 5: the first run (no cursor) is a backfill and writes rows, no events. A live run also stays
silent on a passage more than `RECENT` days old, so a bill that reaches core late never alerts on
its history.

Open States still owns Vermont's bills and their action lists, so this is a hint source
(`primary=False` in `fast.registry`). The roll call runner (`live`) is separate and unchanged.
"""

from __future__ import annotations

import hashlib
import sys
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.vt_legislature.passed import (
    LISTS,
    SOURCE,
    Passed,
    ShapeChanged,
    parse_passed,
    passed_url,
)
from kestrel_ingest.backfill.seed import BY_ABBR, jurisdiction_id
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, Fetcher, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline import early
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.commit import Event, record_events
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor

VT = jurisdiction_id(BY_ABBR["vt"])
TZ = "America/New_York"
RECENT = timedelta(days=7)  # a passage older than this is history: stored, never announced


def biennium_year(today: date) -> int:
    """The site's year for a biennium is its second year: 2026 for 2025-2026."""
    return today.year if today.year % 2 == 0 else today.year + 1


def _bill(cur: Any, year: int, row: Passed) -> tuple[Any, str] | None:
    """The stored bill, locked until this run commits, so an Open States commit settling the same
    bill never misses this run's uncommitted hint (as the Congress hint runners do)."""
    cur.execute(
        "select b.id, b.identifier from core.bills b join core.sessions s on s.id = b.session_id"
        " where s.jurisdiction_id = %s and s.identifier = %s and b.bill_type = %s"
        " and b.base_number = %s for update of b",
        (VT, f"{year - 1}-{year}", row.bill.bill_type, row.bill.number),
    )
    found = cur.fetchone()
    return None if found is None else (found[0], found[1])


def apply_rows(
    conn: Any,
    year: int,
    rows: list[Passed],
    raw_object_id: int | None,
    run_id: int,
    kind: RunKind,
    today: date,
) -> dict[str, int]:
    """Write each row's hint and, when it is news, its event. One transaction."""
    counts = {"changed": 0, "events": 0, "unknown_bill": 0}
    cur = conn.cursor()
    for passed in rows:
        bill = _bill(cur, year, passed)
        if bill is None:
            counts["unknown_bill"] += 1
            continue
        bill_id, identifier = bill
        hint = early.HintRow(
            bill_id=bill_id,
            identifier=identifier,
            source=SOURCE,
            chamber_id=passed.chamber_id,
            acted_on=passed.acted_on,
            family="final",
            prevailed=True,
            yeas=None,
            nays=None,
            description=passed.description,
            source_ref=passed.source_ref,
        )
        counts["changed"] += 1
        live = kind == "live" and passed.acted_on >= today - RECENT
        news = early.record_hint(cur, hint, raw_object_id, run_id, live=live)
        if news is not None:
            key, payload = news
            if passed.act:
                payload["act"] = passed.act
            event = Event("action.added", key, passed.acted_on, payload)
            counts["events"] += record_events(cur, bill_id, [event], run_id)
    conn.commit()
    return counts


def run_live(
    conn: Any, client: Fetcher, store: RawStore, *, now: datetime | None = None
) -> RunResult | None:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    year = biennium_year(today)
    cursor = load_cursor(conn, SOURCE, VT).value
    session = fast.in_session(conn, VT, today)
    due = fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=False,
        checked_at=cursor.get("checked_at"),
        session=session,
        now=now,
        idle_every=idle_every("vt-legislature-milestones"),
    )
    if not due:
        return None
    kind: RunKind = "live" if cursor else "backfill"
    shas: dict[str, str] = dict(cursor.get("shas") or {})
    validators: dict[str, dict[str, str]] = dict(cursor.get("validators") or {})

    def work(ctx: RunContext) -> None:
        for which in LISTS:
            url = passed_url(year, which)
            part = fast.fetch_if_changed(ctx.client, which, url, validators)
            if part is None:
                ctx.counts["unchanged"] += 1
                continue
            sha = hashlib.sha256(part.body).hexdigest()
            if sha == shas.get(url):  # the same bytes: nothing to store or parse (rule 4)
                ctx.counts["unchanged"] += 1
                continue
            ids = ctx.sink(RawObject(RawRef(SOURCE, f"passed/{year}/{which}"), (part,)))
            try:
                rows = parse_passed(part.body, which)
            except ShapeChanged as e:
                ctx.errors.append({"ref": url, "error": f"shape changed: {e}"})
                continue  # stored raw; read again once the parser knows the new shape
            for name, n in apply_rows(
                ctx.conn, year, rows, ids[which], ctx.run_id, kind, today
            ).items():
                ctx.counts[name] += n
            ctx.counts["lists_changed"] += 1
            shas[url] = sha
        # Keep only this biennium's lists.
        wanted = {passed_url(year, w) for w in LISTS}
        save_cursor(
            ctx.conn,
            SOURCE,
            VT,
            Cursor(
                {
                    "shas": {u: s for u, s in shas.items() if u in wanted},
                    "validators": {u: v for u, v in validators.items() if u in wanted},
                    "checked_at": now.isoformat(),
                }
            ),
        )

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=VT,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
    )


# K-762 (decision 0726): no poll probe. The two Bills Passed lists cost at least 60 seconds at
# the site's 30-second Crawl-delay, and fast.serve sets the next probe 15 seconds after the last
# one started, so back-to-back probes would take every slot on legislature.vermont.gov and starve
# the roll call runner on the same host. It stays on cron.


def main(argv: list[str]) -> int:
    return fast.main(
        argv,
        source=SOURCE,
        module="kestrel_ingest.adapters.vt_legislature.milestones",
        run=lambda conn, client, store: run_live(conn, client, store),
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
