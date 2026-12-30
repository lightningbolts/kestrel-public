"""K-478 (decision 0530): the bills an adapter held before it linked fiscal notes, as production
has them, for the fill tests: each committed as a backfill without its links, with the page that
names its notes stored raw under the URL the adapter reads it from (or not stored at all)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from kestrel_ingest.pipeline.adapter import RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import commit_snapshot
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runs import finish_run, start_run, store_raw
from kestrel_ingest.snapshot import BillSnapshot


def hold(
    conn: Any,
    store: RawStore,
    snaps: list[tuple[BillSnapshot, str, bytes | None]],
    *,
    timezone: str,
) -> int:
    """Commit each (snapshot, page URL, page body) as one backfill run of the snapshots' source,
    with no fiscal links; a body of None stores no page. Returns the run id."""
    source, jurisdiction = snaps[0][0].source, snaps[0][0].jurisdiction_id
    run_id = start_run(conn, source, jurisdiction, "backfill")
    for snap, url, body in snaps:
        raw_id = None
        if body is not None:
            part = RawPart("page", url, datetime.now(UTC), 200, "text/html", body)
            raw = RawObject(RawRef(source, snap.source_key), (part,))
            raw_id = store_raw(conn, store, run_id, raw)["page"]
        bare = snap.model_copy(update={"fiscal_links": ()})
        commit_snapshot(
            conn, bare, run_id=run_id, run_kind="backfill", raw_object_id=raw_id, timezone=timezone
        )
    finish_run(conn, run_id, "succeeded", {}, [])
    return run_id


def packages(conn: Any, source: str | None = None) -> list[tuple[Any, ...]]:
    """(source, source key, parse status, version key) of every package, by key."""
    cur = conn.cursor()
    cur.execute(
        "select source, source_key, parse_status, version_key from core.fiscal_note_packages"
        " where %s::text is null or source = %s order by source, source_key",
        (source, source),
    )
    rows = [tuple(r) for r in cur.fetchall()]
    conn.commit()
    return rows
