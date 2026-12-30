"""The Pennsylvania bill runner (K-108, decision 0225).

    python -m kestrel_ingest.adapters.pa_palegis.live

Cron starts it every 5 minutes under `flock -n`. Each start reads the session's Bill History
XML, which the legislature rewrites hourly on weekdays:

1. A HEAD of the export. The server sends no ETag or Last-Modified, but the file name in its
   Content-Disposition carries the export time (`...-202611261932.zip`). An unchanged name ends
   the run: nothing is stored (rule 4).
2. A GET of the zip, stored raw with an `ingest.raw_objects` row before it is parsed (rule 3).
   The same bytes as last time end the run the same way.
3. Each `<bill>` whose `lastUpdate` differs from the one the cursor holds is committed through
   the shared committer, and the cursor keeps its new date. Only those bills are written.

With no cursor the run is a backfill: every bill, no events and no deliveries (rule 5).
Progress is saved every `BACKFILL_CHUNK` bills, so a stopped backfill resumes as a backfill.
A bill that fails is retried by later runs (with its backfill flag) until `MAX_ATTEMPTS`.
Out of session the run happens once a day (`fast.is_due`).

This runner is Pennsylvania's primary source (`fast.registry`); Open States stays the backstop.
The roll calls and the House Daily Session Update come from `pa_palegis.votes`.
"""

from __future__ import annotations

import hashlib
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from kestrel_ingest.adapters.pa_palegis import hearings
from kestrel_ingest.adapters.pa_palegis.parse import (
    PA,
    SOURCE,
    TZ,
    HistoryBill,
    bill_snapshot,
    history_bills,
    history_url,
    session_code,
    unzip_history,
    zip_stamp,
)
from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.live import CountingClient, RunContext
from kestrel_ingest.fast.registry import idle_every
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.commit import commit_snapshot
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import RunKind, load_cursor, save_cursor

BACKFILL_CHUNK = 200  # bills between saved backfill progress
MAX_ATTEMPTS = 5


def _cursor(state: dict[str, Any], now: datetime) -> Cursor:
    return Cursor({**state, "checked_at": now.isoformat()})


def run_live(
    conn: Any, client: Any, store: RawStore, *, now: datetime | None = None
) -> RunResult | None:
    now = now or datetime.now(UTC)
    today = fast.local_today(now, TZ)
    code = session_code(today)
    value = load_cursor(conn, SOURCE, PA).value
    session = fast.in_session(conn, PA, today)
    backfill_open = bool(value.get("backfill"))
    if not fast.is_due(
        has_cursor=bool(value),
        backfill_open=backfill_open,
        checked_at=value.get("checked_at"),
        session=session,
        now=now,
        idle_every=idle_every("pa-palegis"),
    ):
        return None
    kind: RunKind = "live" if value and not backfill_open else "backfill"
    state: dict[str, Any] = {
        "session": value.get("session", code),
        "stamp": value.get("stamp"),
        "sha": value.get("sha"),
        "updated": dict(value.get("updated") or {}),
        "retry": {k: dict(v) for k, v in (value.get("retry") or {}).items()},
    }
    if kind == "backfill":
        state["backfill"] = True
    if state["session"] != code:
        # A new General Assembly: its bills are new bills, and the old cursor names none.
        state.update(session=code, stamp=None, sha=None, updated={}, retry={})

    def work(ctx: RunContext) -> None:
        url = history_url(code)
        waiting = bool(state["retry"]) or kind == "backfill"
        head = ctx.client.head(url)
        if head.status != 200:
            raise fast.FetchFailed(f"{url}: HEAD {head.status}")
        stamp = zip_stamp(head.disposition)
        if stamp is not None and stamp == state["stamp"] and not waiting:
            ctx.counts["unchanged"] += 1
            save_cursor(ctx.conn, SOURCE, PA, _cursor(state, now))
            return
        resp = ctx.client.get(url)
        if resp.status != 200:
            raise fast.FetchFailed(f"{url}: HTTP {resp.status}")
        sha = hashlib.sha256(resp.body).hexdigest()
        stamp = zip_stamp(resp.disposition) or stamp
        if sha == state["sha"] and not waiting:
            ctx.counts["unchanged"] += 1
            state["stamp"] = stamp
            save_cursor(ctx.conn, SOURCE, PA, _cursor(state, now))
            return
        ids = ctx.sink(
            RawObject(
                RawRef(SOURCE, f"{code}/history/{stamp or sha[:16]}"),
                (fast.part_of("history", resp),),
            )
        )
        bills = history_bills(unzip_history(resp.body))
        ctx.counts["bills_in_file"] = len(bills)
        changed = [
            b
            for b in bills
            if state["updated"].get(b.bill_id) != b.updated or b.bill_id in state["retry"]
        ]
        ctx.counts["bills_updated"] = len(changed)
        for i, bill in enumerate(changed, start=1):
            _commit(ctx, bill, ids["history"], kind, state)
            if kind == "backfill" and i % BACKFILL_CHUNK == 0:
                save_cursor(ctx.conn, SOURCE, PA, _cursor(state, now))
        state.update(stamp=stamp, sha=sha)
        state.pop("backfill", None)
        save_cursor(ctx.conn, SOURCE, PA, _cursor(state, now))

    return fast.run_cycle(
        conn,
        CountingClient(client),
        store,
        source=SOURCE,
        jurisdiction_id=PA,
        kind=kind,
        now=now,
        today=today,
        session=session,
        work=work,
    )


def _commit(
    ctx: RunContext, bill: HistoryBill, raw_object_id: int, kind: RunKind, state: dict[str, Any]
) -> None:
    retry = state["retry"]
    entry = retry.get(bill.bill_id, {"attempts": 0, "backfill": kind == "backfill"})
    # A bill that first failed in the backfill is still history when a live run recovers it.
    bill_kind: RunKind = "backfill" if entry.get("backfill") else kind
    try:
        done = commit_snapshot(
            ctx.conn,
            bill_snapshot(bill),
            run_id=ctx.run_id,
            run_kind=bill_kind,
            raw_object_id=raw_object_id,
            timezone=TZ,
        )
    except Exception as e:  # one bad bill must not stop the run
        ctx.conn.rollback()
        attempts = int(entry.get("attempts", 0)) + 1
        ctx.errors.append({"ref": bill.bill_id, "error": f"{type(e).__name__}: {e}"})
        if attempts >= MAX_ATTEMPTS:
            ctx.errors.append({"ref": bill.bill_id, "error": f"gave up after {attempts} runs"})
            retry.pop(bill.bill_id, None)
            state["updated"][bill.bill_id] = bill.updated  # read again when it next changes
        else:
            retry[bill.bill_id] = {**entry, "attempts": attempts}
        return
    retry.pop(bill.bill_id, None)
    state["updated"][bill.bill_id] = bill.updated
    ctx.counts["changed" if done.changed else "unchanged"] += 1
    ctx.counts["events"] += done.recorded


def _with_hearings(conn: Any, client: Any, store: Any, result: Any) -> Any:
    heard = hearings.run_hearings_live(conn, client, store)
    return result or heard


class HistoryProbe:
    """The cheap check of poll mode (K-762, decision 0726): a HEAD of the session's Bill History
    export, the first request the run makes. The server sends no ETag or Last-Modified, so there
    is no conditional GET to send; the file name in Content-Disposition carries the export stamp
    (`...-202611261932.zip`), and a new stamp is a change. A new General Assembly's session code
    is a change too. A HEAD with no stamp is not a change: the safety sweep's full cycle reads
    the zip and compares its SHA-256."""

    def __init__(self, *, now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._now = now
        self.url: str | None = None
        self.stamp: str | None = None

    def __call__(self, client: Any) -> bool:
        today = fast.local_today(self._now(), TZ)
        url = history_url(session_code(today))
        head = client.head(url)
        if head.status != 200:
            raise fast.FetchFailed(f"{url}: HEAD {head.status}")
        stamp = zip_stamp(head.disposition)
        before, self.url, self.stamp = (self.url, self.stamp), url, stamp
        if before[0] is None:
            return False  # the start run just read it: a baseline
        return url != before[0] or (stamp is not None and stamp != before[1])


def main(argv: list[str]) -> int:
    return fast.main(
        argv,
        source=SOURCE,
        module="kestrel_ingest.adapters.pa_palegis.live",
        run=lambda conn, client, store: _with_hearings(
            conn, client, store, run_live(conn, client, store)
        ),
        probe=HistoryProbe(),
        jurisdiction_id=PA,
        timezone=TZ,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
