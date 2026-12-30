"""Fill the Maryland floor roll calls stored without casts (K-356, decision 0427).

A reprinted House tally sheet can hand its "- COPY -" stamp over joined to the closing line
("COPY - * Indicates Vote Change"). Until decision 0427 the parser took that line for one more
name, the names did not add up, and the roll call was stored with its counts only. This reads
each such roll call's stored sheet again (rule 3: no request to the Assembly):

    python -m kestrel_ingest.adapters.md_mgaleg.live --fill-casts [--dry-run]

A floor sheet is posted once under its sequence number, and every sheet the adapter read is in
the raw store under its URL. A roll call whose sheet now adds up gets its casts
(`commit.add_cast_rows`, the one writer of bill tables), linked by name
(`cast_names.link_cast_names`), and is counted again (`commit.recount_votes`): a roll call that
announced `vote.recorded` keeps its hold for a person (decision 0025), so a catch-up never sends
an old alert. The run is a `backfill`: no events and no deliveries (rule 5). A roll call filled
once has casts and is not read again, so a second run changes nothing. `--dry-run` writes
nothing and opens no run.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from kestrel_ingest.adapters.md_mgaleg.endpoints import HOST
from kestrel_ingest.adapters.md_mgaleg.parse import MD, SOURCE
from kestrel_ingest.adapters.md_mgaleg.votes import parse_floor
from kestrel_ingest.pipeline.cast_names import link_cast_names
from kestrel_ingest.pipeline.commit import add_cast_rows, recount_votes
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import finish_run, start_run

# Maryland's live floor roll calls with no casts ('2026RS/votes/house/1050'), each with the
# sheet stored last under its URL, if any.
_CASTLESS = """
select v.id::text, v.source_key, s.object_key
  from core.votes v
  join core.bills b on b.id = v.bill_id
  left join lateral (
    select r.object_key from ingest.raw_objects r
     where r.url = %s || '/' || v.source_key || '.pdf' and r.source = %s
     order by r.fetched_at desc, r.id desc limit 1) s on true
 where b.jurisdiction_id = %s and v.removed_at is null and v.record_kind = 'roll_call'
   and v.source_key ~ '^[0-9]{4}[A-Z0-9]+/votes/(house|senate)/[0-9]+$'
   and not exists (select 1 from core.vote_casts c where c.vote_id = v.id)
 order by v.source_key
"""


def fill(
    conn: Any, store: RawStore, *, dry_run: bool = False
) -> tuple[Counter[str], list[dict[str, str]]]:
    """Fill every stored floor roll call without casts whose sheet now adds up (module
    docstring)."""
    counts: Counter[str] = Counter()
    errors: list[dict[str, str]] = []
    cur = conn.cursor()
    cur.execute(_CASTLESS, (HOST, SOURCE, MD))
    rows = cur.fetchall()
    conn.commit()
    filled: list[str] = []
    for vote_id, source_key, object_key in rows:
        counts["votes_without_casts"] += 1
        if object_key is None:  # written by a source that stored no sheet
            counts["votes_without_sheet"] += 1
            continue
        try:
            sheet = parse_floor(store.get(str(object_key)))
        except Exception as e:  # a missing object or a sheet of another shape
            errors.append({"ref": str(source_key), "error": f"{type(e).__name__}: {e}"})
            continue
        if sheet.count_failed or not sheet.casts:
            counts["votes_still_short"] += 1
            continue
        counts["votes_filled"] += 1
        counts["casts_added"] += len(sheet.casts)
        if not dry_run:
            add_cast_rows(cur, [(str(vote_id), c.name, c.position) for c in sheet.casts])
            filled.append(str(vote_id))
    if dry_run or not filled:
        conn.rollback()
        return counts, errors
    counts["casts_linked"] += link_cast_names(cur, filled)
    counts["votes_now_match"] += recount_votes(cur, filled)
    conn.commit()
    return counts, errors


def run_fill(conn: Any, store: RawStore, *, dry_run: bool = False) -> RunResult:
    """One fill, as a `backfill` run of `md-mgaleg` (none when dry)."""
    if dry_run:
        counts, errors = fill(conn, store, dry_run=True)
        return RunResult(0, "dry_run", counts, errors)
    run_id = start_run(conn, SOURCE, MD, "backfill")
    try:
        counts, errors = fill(conn, store)
    except Exception as e:
        conn.rollback()
        finish_run(conn, run_id, "failed", {}, [{"ref": "", "error": f"{type(e).__name__}: {e}"}])
        raise
    status = "partial" if errors else "succeeded"
    finish_run(conn, run_id, status, dict(counts), errors)
    return RunResult(run_id, status, counts, errors)
