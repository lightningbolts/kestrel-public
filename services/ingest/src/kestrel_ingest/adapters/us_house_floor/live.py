"""The House Clerk floor summary runner (K-106, decision 0153).

    python -m kestrel_ingest.adapters.us_house_floor.live

Cron starts it every minute, twice (once at :00 and once at :30), so the Clerk's file is read
every 30 seconds while the House sits. Each start makes one conditional GET of today's file
(`clerk.house.gov/floor/<YYYYMMDD>.xml`, Eastern) and one of each earlier day the Clerk has not
yet marked finished (a sitting can run past midnight). An unchanged file answers 304 with no
body, and nothing is stored (rule 4). A changed file is stored raw before it is parsed (rule 3).

Each result on a bill Kestrel holds is a hint in `core.early_actions` (`pipeline.early`): the
first time, one `action.added` event that names the Clerk's floor summary; an edit of a result
already sent, nothing; and when BILLSTATUS later carries the action, `settle` confirms it with no
second alert or corrects it with one. A bill Kestrel lacks is counted and skipped: BILLSTATUS
brings it with its own alert.

The roll call numbers the file names are kept in the cursor (`rolls`, the highest per year). The
`us-votes` runner reads them and fetches the House roll calls up to that number, instead of
probing blind (decision 0153).

The first run (no cursor) is a backfill: it writes hint rows and no events (rule 5).
"""

from __future__ import annotations

import hashlib
import sys
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from kestrel_ingest.adapters.us_house_floor.parse import (
    SOURCE,
    FloorDay,
    Hint,
    floor_url,
    hints,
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
KEEP_DAYS = 3  # an unfinished day is read again for this many days, then dropped


def _bill(cur: Any, hint: Hint) -> tuple[Any, str] | None:
    """The stored bill, locked for update until this run commits, as the Senate press runner
    does: a BILLSTATUS commit locks the same row while it writes actions and settles hints, so
    the two never miss each other's uncommitted rows and alert twice."""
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
            chamber_id="us-lower",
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


def _days(today: date, held: dict[str, dict[str, Any]]) -> list[date]:
    """Today, and each recent day the Clerk has not marked finished."""
    out = {today}
    for raw, state in held.items():
        day = date.fromisoformat(raw)
        if not state.get("finished") and today - timedelta(days=KEEP_DAYS) <= day < today:
            out.add(day)
    return sorted(out)


def _note_rolls(rolls: dict[str, int], floor: FloorDay) -> None:
    for year, number in floor.rolls:
        rolls[str(year)] = max(number, int(rolls.get(str(year), 0)))


def run_live(
    conn: Any,
    client: Fetcher,
    store: RawStore,
    *,
    now: datetime | None = None,
    note: Callable[[dict[str, dict[str, Any]]], None] | None = None,
) -> RunResult | None:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    cursor = load_cursor(conn, SOURCE, US).value
    held: dict[str, dict[str, Any]] = {k: dict(v) for k, v in (cursor.get("days") or {}).items()}
    if note is not None:
        note(held)  # the probe learns which unfinished day a sitting may still be writing
    session = fast.in_session(conn, US, today)
    due = fast.is_due(
        has_cursor=bool(cursor),
        backfill_open=False,
        checked_at=cursor.get("checked_at"),
        session=session,
        now=now,
        idle_every=idle_every("us-house-floor"),
    )
    if not due:
        return None
    kind: RunKind = "live" if cursor else "backfill"
    validators: dict[str, dict[str, str]] = dict(cursor.get("validators") or {})
    rolls: dict[str, int] = dict(cursor.get("rolls") or {})

    def work(ctx: RunContext) -> None:
        for day in _days(today, held):
            url = floor_url(day)
            got = validators.get(url, {})
            resp = ctx.client.get(url, etag=got.get("etag"), last_modified=got.get("last_modified"))
            if resp.status == 304:
                ctx.counts["unchanged"] += 1
                continue
            if resp.status == 404:  # the House did not sit that day, or not yet
                ctx.counts["no_file"] += 1
                continue
            if resp.status != 200:
                raise fast.FetchFailed(f"{url}: HTTP {resp.status}")
            fresh = {k: v for k, v in (("etag", resp.etag), ("last_modified", resp.last_modified))}
            validators[url] = {k: v for k, v in fresh.items() if v}
            state = held.setdefault(day.isoformat(), {})
            sha = hashlib.sha256(resp.body).hexdigest()
            if sha == state.get("sha"):  # a new ETag on the same bytes: nothing to store
                ctx.counts["unchanged"] += 1
                continue
            ids = ctx.sink(
                RawObject(RawRef(SOURCE, f"floor/{day:%Y%m%d}"), (fast.part_of("floor", resp),))
            )
            floor = parse_floor(resp.body)
            for name, n in apply_hints(
                ctx.conn, hints(floor), ids["floor"], ctx.run_id, kind
            ).items():
                ctx.counts[name] += n
            ctx.counts["files_changed"] += 1
            _note_rolls(rolls, floor)
            state.update(sha=sha, finished=floor.finished)
        # Forget days past the window, and their validators.
        oldest = today - timedelta(days=KEEP_DAYS)
        for raw in [k for k in held if date.fromisoformat(k) < oldest]:
            held.pop(raw)
            validators.pop(floor_url(date.fromisoformat(raw)), None)
        if note is not None:
            note(held)
        save_cursor(
            ctx.conn,
            SOURCE,
            US,
            Cursor(
                {
                    "days": held,
                    "validators": validators,
                    "rolls": rolls,
                    "checked_at": now.isoformat(),
                }
            ),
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


def named_rolls(conn: Any, *, now: datetime, max_age: timedelta) -> dict[int, int] | None:
    """The highest roll call number per year the floor summary has named, for the `us-votes`
    runner. None when this runner has not checked within `max_age` (it is off, or failing): the
    votes runner then probes blind as before."""
    value = load_cursor(conn, SOURCE, US).value
    checked = value.get("checked_at")
    if not checked or now - datetime.fromisoformat(checked) > max_age:
        return None
    return {int(y): int(n) for y, n in (value.get("rolls") or {}).items()}


class FloorProbe:
    """The cheap check of poll mode (K-762, decision 0726): a conditional GET of today's floor
    file, with its validators and last SHA-256 kept in memory. Unchanged bytes cost a 304 and
    write nothing. A new day's file is a change, and a day with no file yet becomes one when the
    Clerk posts it. After local midnight it also watches yesterday's file while the run's cursor
    still calls that day unfinished, so a sitting past midnight is seen within one probe."""

    def __init__(self, *, now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._now = now
        self.state = fast.SourceProbe()
        self.day: date | None = None
        self.unfinished: set[date] = set()

    def note(self, held: dict[str, dict[str, Any]]) -> None:
        """The run's cursor just told us which recent days it still reads."""
        self.unfinished = {
            date.fromisoformat(raw) for raw, state in held.items() if not state.get("finished")
        }

    def __call__(self, client: Fetcher) -> bool:
        today = fast.local_today(self._now(), TZ)
        if self.day is None:
            self.day = today
            self.state.check(client, floor_url(today))  # the start run just read it: a baseline
            return False
        urls = [floor_url(today)]
        yesterday = today - timedelta(days=1)
        if yesterday in self.unfinished:
            urls.append(floor_url(yesterday))
        changed = today != self.day
        self.day = today
        return self.state.changed(client, urls) or changed


def main(argv: list[str]) -> int:
    probe = FloorProbe()
    return fast.main(
        argv,
        source=SOURCE,
        module="kestrel_ingest.adapters.us_house_floor.live",
        run=lambda conn, client, store: run_live(conn, client, store, note=probe.note),
        probe=probe,
        jurisdiction_id=US,
        timezone=TZ,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
