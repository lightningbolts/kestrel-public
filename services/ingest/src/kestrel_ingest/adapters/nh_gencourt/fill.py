"""Fill the New Hampshire roll calls stored without casts (K-356, decision 0427).

A Docket row for a "Special Order" motion is dated as a notice, the day the clerk entered it,
so its roll call did not meet the summary row of the day it was taken. The Docket's copy was
stored with its totals only, beside the summary row's own copy with the names. Since decision
0427 a Docket row that meets no summary row on its day takes the one of the day its roll call
text prints, and the two copies are one vote with its casts.

    python -m kestrel_ingest.adapters.nh_gencourt.live --fill-casts [--dry-run]

Every poll parses the whole dump, but commits only the bills whose snapshot changed, and only
when a file changed: out of session nothing would commit the corrected bills. This reads the
files the cursor names back from the raw store (rule 3: no request to the General Court), parses
them, and commits, as a `backfill` run (no events, no deliveries, rule 5), each bill that holds a
roll call stored without casts and whose snapshot differs from the one last committed. The
stored copy without casts is removed and the named copy, under its own key, takes the Docket's
motion. The cursor's digests move, so a second run, and the next poll, commit nothing.
`--dry-run` writes nothing and opens no run.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from kestrel_ingest.adapters.nh_gencourt.live import digest, read_back
from kestrel_ingest.adapters.nh_gencourt.parse import FILES, NH, SOURCE, TZ, Dump, parse_dump
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.commit import commit_snapshot
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import finish_run, load_cursor, save_cursor, start_run

# This adapter's live roll calls with no casts ('2026/H/HB1824/20260623/151-180').
_CASTLESS = """
select v.source_key
  from core.votes v join ingest.raw_objects r on r.id = v.raw_object_id
 where r.source = %s and v.removed_at is null and v.record_kind = 'roll_call'
   and not exists (select 1 from core.vote_casts c where c.vote_id = v.id)
 order by v.source_key
"""


def _bill_key(vote_key: str) -> str:
    """'2026/H/HB1824/20260623/151-180' -> '2026/HB1824', the bill snapshot's key."""
    parts = vote_key.split("/")
    return f"{parts[0]}/{parts[2]}"


def fill(
    conn: Any, store: RawStore, run_id: int | None
) -> tuple[Counter[str], list[dict[str, str]]]:
    """Commit the bills with a roll call stored without casts whose snapshot changed (module
    docstring). With no `run_id` (a dry run) nothing is written."""
    counts: Counter[str] = Counter()
    errors: list[dict[str, str]] = []
    cursor = load_cursor(conn, SOURCE, NH).value
    files: dict[str, dict[str, Any]] = dict(cursor.get("files") or {})
    if not files or cursor.get("backfill_open"):
        raise RuntimeError(f"{SOURCE}: the first backfill has not finished; run the adapter first")
    bodies: dict[str, bytes] = {}
    for name in FILES:
        body = read_back(store, files.get(name, {}))
        if body is None:
            raise RuntimeError(f"{SOURCE}: {FILES[name]} is not in the raw store")
        bodies[name] = body
    cur = conn.cursor()
    cur.execute(_CASTLESS, (SOURCE,))
    castless = [str(r[0]) for r in cur.fetchall()]
    conn.commit()
    counts["votes_without_casts"] = len(castless)
    bills = {_bill_key(k) for k in castless}
    digests: dict[str, str] = dict(cursor.get("bills") or {})
    todo = []
    for snap in parse_dump(Dump(bodies)):
        if snap.source_key not in bills:
            continue
        d = digest(snap)
        if digests.get(snap.source_key) == d:
            counts["bills_unchanged"] += 1
            continue
        todo.append((snap, d))
    counts["bills_changed"] = len(todo)
    if run_id is None:
        return counts, errors
    for snap, d in todo:
        try:
            result = commit_snapshot(
                conn,
                snap,
                run_id=run_id,
                run_kind="backfill",
                raw_object_id=files["docket"]["raw_id"],
                timezone=TZ,
            )
        except Exception as e:  # one bad bill must not stop the run
            conn.rollback()
            errors.append({"ref": snap.source_key, "error": f"{type(e).__name__}: {e}"})
            continue
        digests[snap.source_key] = d
        counts["bills_committed"] += 1
        counts["events"] += result.recorded
    save_cursor(conn, SOURCE, NH, Cursor({**cursor, "bills": digests}))
    cur.execute(_CASTLESS, (SOURCE,))
    counts["votes_without_casts_after"] = len(cur.fetchall())
    conn.commit()
    return counts, errors


def run_fill(conn: Any, store: RawStore, *, dry_run: bool = False) -> RunResult:
    """One fill, as a `backfill` run of `nh-gencourt` (none when dry)."""
    if dry_run:
        counts, errors = fill(conn, store, None)
        return RunResult(0, "dry_run", counts, errors)
    run_id = start_run(conn, SOURCE, NH, "backfill")
    try:
        counts, errors = fill(conn, store, run_id)
    except Exception as e:
        conn.rollback()
        finish_run(conn, run_id, "failed", {}, [{"ref": "", "error": f"{type(e).__name__}: {e}"}])
        raise
    status = "partial" if errors else "succeeded"
    finish_run(conn, run_id, status, dict(counts), errors)
    return RunResult(run_id, status, counts, errors)
