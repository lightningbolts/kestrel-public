"""Fill the Connecticut Senate roll calls stored without casts (K-356, decision 0427).

The Senate's roll call PDFs mark a member absent and not voting with A, which the parser did
not read until decision 0427, so every Senate roll call with an absent member was stored with
its counts only (`count_failed`). This reads each such roll call's stored PDF again (rule 3: no
request to the CGA):

    python -m kestrel_ingest.adapters.ct_cga.live --fill-casts [--dry-run]

A roll call whose PDF now adds up gets its casts (`commit.add_cast_rows`, the one writer of bill
tables), linked by name (`cast_names.link_cast_names`), and is counted again
(`commit.recount_votes`): a roll call that announced `vote.recorded` keeps its hold for a person
(decision 0025), so a catch-up never sends an old alert. The run is a `backfill`: no events and
no deliveries (rule 5). A roll call filled once has casts and is not read again, so a second run
changes nothing. A filled roll call also leaves the live runner's recheck rotation
(`vote_recheck` in the cursor, K-265), which re-reads only roll calls whose counts failed.
`--dry-run` writes nothing and opens no run.
"""

from __future__ import annotations

from collections import Counter
from typing import Any
from urllib.parse import urlsplit

from kestrel_ingest.adapters.ct_cga.parse import (
    CT,
    SOURCE,
    VOTES_SOURCE,
    parse_roll_call,
    pdf_text,
    vote_file,
    vote_snap,
)
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.cast_names import link_cast_names
from kestrel_ingest.pipeline.commit import add_cast_rows, recount_votes
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import finish_run, load_cursor, save_cursor, start_run

# This adapter's live roll calls with no casts, with the PDF each was written from.
_CASTLESS = """
select v.id::text, v.source_key, r.url, r.object_key
  from core.votes v join ingest.raw_objects r on r.id = v.raw_object_id
 where r.source = %s and v.removed_at is null and v.record_kind = 'roll_call'
   and not exists (select 1 from core.vote_casts c where c.vote_id = v.id)
 order by v.source_key
"""


def fill(
    conn: Any, store: RawStore, *, dry_run: bool = False
) -> tuple[Counter[str], list[dict[str, str]]]:
    """Fill every stored roll call without casts whose PDF now adds up (module docstring)."""
    counts: Counter[str] = Counter()
    errors: list[dict[str, str]] = []
    cursor = load_cursor(conn, SOURCE, CT).value
    cur = conn.cursor()
    cur.execute(_CASTLESS, (VOTES_SOURCE,))
    rows = cur.fetchall()
    conn.commit()
    filled: list[str] = []
    paths: list[str] = []
    for vote_id, source_key, url, object_key in rows:
        counts["votes_without_casts"] += 1
        vf = vote_file(urlsplit(str(url)).path)
        try:
            if vf is None:
                raise ValueError(f"not a roll call PDF: {url}")
            snap = vote_snap(vf, parse_roll_call(pdf_text(store.get(str(object_key))), vf))
        except Exception as e:  # a missing object or a PDF of another shape
            errors.append({"ref": str(source_key), "error": f"{type(e).__name__}: {e}"})
            continue
        if not snap.casts:
            counts["votes_still_short"] += 1
            continue
        counts["votes_filled"] += 1
        counts["casts_added"] += len(snap.casts)
        if not dry_run:
            add_cast_rows(cur, [(str(vote_id), c.name_raw, c.position) for c in snap.casts])
            filled.append(str(vote_id))
            paths.append(vf.path)
    if dry_run or not filled:
        conn.rollback()
        return counts, errors
    counts["casts_linked"] += link_cast_names(cur, filled)
    counts["votes_now_match"] += recount_votes(cur, filled)
    recheck = dict(cursor.get("vote_recheck") or {})
    if recheck.keys() & set(paths):
        for path in paths:
            recheck.pop(path, None)
        save_cursor(conn, SOURCE, CT, Cursor({**cursor, "vote_recheck": recheck}))  # commits
    conn.commit()
    return counts, errors


def run_fill(conn: Any, store: RawStore, *, dry_run: bool = False) -> RunResult:
    """One fill, as a `backfill` run of `ct-cga` (none when dry)."""
    if dry_run:
        counts, errors = fill(conn, store, dry_run=True)
        return RunResult(0, "dry_run", counts, errors)
    run_id = start_run(conn, SOURCE, CT, "backfill")
    try:
        counts, errors = fill(conn, store)
    except Exception as e:
        conn.rollback()
        finish_run(conn, run_id, "failed", {}, [{"ref": "", "error": f"{type(e).__name__}: {e}"}])
        raise
    status = "partial" if errors else "succeeded"
    finish_run(conn, run_id, status, dict(counts), errors)
    return RunResult(run_id, status, counts, errors)
