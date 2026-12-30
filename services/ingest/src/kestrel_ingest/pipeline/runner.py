"""Run one adapter through the five steps (spec section 5). Shared by every source.

For each ref: fetch, store every payload (step 1) before parsing, parse (step 2), then commit
each snapshot in its own transaction (steps 3 to 5). A bill that fails is logged in the run's
errors and the run goes on; the run is then 'partial' and the cursor stays where it was, so
the next run tries those bills again.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any, Protocol

from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.commit import commit_snapshot
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runs import (
    RunKind,
    finish_run,
    load_cursor,
    save_cursor,
    start_run,
    store_raw,
)
from kestrel_ingest.snapshot import BillSnapshot
from kestrel_ingest.text.hosts import no_text_job
from kestrel_ingest.text.tiers import queue_fetches


class RunnableAdapter(Protocol):
    name: str
    jurisdictions: list[str]
    raw_sink: Callable[[RawObject], None] | None
    skipped: list[str]

    def changed_since(self, cursor: Cursor) -> Iterable[RawRef]: ...
    def next_cursor(self) -> Cursor: ...
    def fetch(self, ref: RawRef) -> RawObject: ...
    def parse(self, raw: RawObject) -> list[BillSnapshot]: ...


@dataclass
class RunResult:
    run_id: int
    status: str
    counts: Counter[str] = field(default_factory=Counter)
    errors: list[dict[str, str]] = field(default_factory=list)


def _sink(conn: Any, store: RawStore, run_id: int) -> Callable[[RawObject], None]:
    def sink(raw: RawObject) -> None:
        store_raw(conn, store, run_id, raw)

    return sink


def run_refs(
    conn: Any,
    adapter: RunnableAdapter,
    store: RawStore,
    run_id: int,
    kind: RunKind,
    refs: Iterable[RawRef],
    *,
    timezone: str,
    prepare: Callable[[BillSnapshot], None] | None = None,
    kind_of: Callable[[BillSnapshot], RunKind] | None = None,
) -> RunResult:
    """Fetch, store, parse, and commit each ref inside an open run. `prepare`, when given, runs
    before the first bill of each session (and again until its work is committed). `kind_of`,
    when given, picks the run kind for one snapshot (a live run may write one bill as a
    backfill). A bill a live run writes as a backfill still gets its text queued, behind live
    work (decision 0051)."""
    result = RunResult(run_id, "running")
    adapter.raw_sink = _sink(conn, store, run_id)
    prepared: set[tuple[str, str]] = set()  # sessions whose `prepare` is committed
    for ref in refs:
        try:
            raw = adapter.fetch(ref)
            result.counts["fetched"] += len(raw.parts)
            ids = store_raw(conn, store, run_id, raw)
            snaps = adapter.parse(raw)
            result.counts["parsed"] += len(snaps)
            for snap in snaps:
                session = (snap.jurisdiction_id, snap.session_identifier)
                pending = False
                if prepare is not None and session not in prepared:
                    prepare(snap)
                    # Once its work is committed, a session is prepared for the rest of the
                    # run: `prepare` ensures the bill's session, the same for every bill of it
                    # (decision 0364). Work left in the open transaction counts only once the
                    # bill's own commit keeps it.
                    pending = bool(getattr(conn, "_in_transaction", True))
                    if not pending:
                        prepared.add(session)
                snap_kind = kind if kind_of is None else kind_of(snap)
                done = commit_snapshot(
                    conn,
                    snap,
                    run_id=run_id,
                    run_kind=snap_kind,
                    raw_object_id=ids.get("legislation") or next(iter(ids.values()), None),
                    timezone=timezone,
                )
                if pending and (done.changed or done.relinked):
                    prepared.add(session)
                if kind != "backfill" and snap_kind == "backfill" and done.changed:
                    _queue_text(conn, done.bill_id)
                result.counts["changed" if done.changed else "unchanged"] += 1
                result.counts["events"] += done.recorded
        except Exception as e:  # one bad bill must not stop the run
            conn.rollback()
            result.errors.append({"ref": ref.key, "error": f"{type(e).__name__}: {e}"})
    result.counts["skipped"] = len(adapter.skipped)
    return result


def _queue_text(conn: Any, bill_id: str) -> None:
    """Queue text for a bill's versions that have none, at the bill's backlog tier (6 to 8,
    behind live jobs at 5). A bill a live run writes silently would otherwise wait for the
    backlog (decision 0051); the commit queues only versions whose URL is new (decision 0312)."""
    cur = conn.cursor()
    cur.execute(
        "select id, url from core.bill_versions"
        " where bill_id = %s and text_sha256 is null and removed_at is null order by ordinal",
        (bill_id,),
    )
    ids = [r[0] for r in cur.fetchall() if not no_text_job(r[1])]
    queue_fetches(cur, bill_id, ids, live=False)
    conn.commit()


def run_adapter(
    conn: Any,
    adapter: RunnableAdapter,
    store: RawStore,
    *,
    kind: RunKind,
    jurisdiction_id: str,
    timezone: str,
    prepare: Callable[[BillSnapshot], None] | None = None,
) -> RunResult:
    """One scheduled run: changed_since from the stored cursor, every ref, then the cursor."""
    run_id = start_run(conn, adapter.name, jurisdiction_id, kind)
    adapter.raw_sink = _sink(conn, store, run_id)
    try:
        refs = list(adapter.changed_since(load_cursor(conn, adapter.name, jurisdiction_id)))
        result = run_refs(
            conn, adapter, store, run_id, kind, refs, timezone=timezone, prepare=prepare
        )
    except BaseException as e:  # an interrupt or exit closes the run as failed too
        conn.rollback()
        finish_run(conn, run_id, "failed", {}, [{"ref": "", "error": f"{type(e).__name__}: {e}"}])
        raise
    result.status = "partial" if result.errors else "succeeded"
    if not result.errors:
        save_cursor(conn, adapter.name, jurisdiction_id, adapter.next_cursor())
    finish_run(conn, run_id, result.status, dict(result.counts), result.errors)
    return result
