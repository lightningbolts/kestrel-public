"""Give Maryland's stored bills the fiscal notes their stored pages name (K-464, decision 0517).

    python -m kestrel_ingest.adapters.md_mgaleg.live --fill-fiscal [--dry-run]

Until K-464 the adapter read each bill page's history and left its "Analysis" row unread. The
live runner fetches a bill page again only when the bill changes, so the bills it already holds
would wait months for their notes. This reads the page stored last for each Maryland bill the
adapter wrote (rule 3: no request to the Assembly) and writes the Fiscal and Policy Note it names
through the committer's one writer of link-only packages (`commit.write_fiscal_links`). The run
is a `backfill`: no events (rule 5). It writes nothing that is already stored, so a second run
changes nothing. The bill's own hash is left alone: the next live read of the bill takes the
link into it. `--dry-run` writes nothing and opens no run.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from kestrel_ingest.adapters.md_mgaleg.endpoints import HOST
from kestrel_ingest.adapters.md_mgaleg.fiscal import fiscal_links
from kestrel_ingest.adapters.md_mgaleg.parse import MD, SOURCE
from kestrel_ingest.pipeline.commit import write_fiscal_links
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import finish_run, start_run

# Each bill the adapter keys ('2026RS/HB0001'), with the page stored last under its URL
# (endpoints.details): '<host>/mgawebsite/Legislation/Details/hb0001?ys=2026RS'.
_STORED_PAGES = """
select k.bill_id::text, k.source_key, p.id, p.object_key
  from core.bill_source_ids k
  join core.bills b on b.id = k.bill_id
  cross join lateral (
    select r.id, r.object_key from ingest.raw_objects r
     where r.url = %s || '/mgawebsite/Legislation/Details/'
                   || lower(split_part(k.source_key, '/', 2))
                   || '?ys=' || split_part(k.source_key, '/', 1)
       and r.source = %s
     order by r.fetched_at desc, r.id desc limit 1) p
 where k.source = %s and b.jurisdiction_id = %s
 order by k.source_key
"""


def fill(
    conn: Any, store: RawStore, run_id: int | None, *, dry_run: bool = False
) -> tuple[Counter[str], list[dict[str, str]]]:
    counts: Counter[str] = Counter()
    errors: list[dict[str, str]] = []
    cur = conn.cursor()
    cur.execute(_STORED_PAGES, (HOST, SOURCE, SOURCE, MD))
    rows = cur.fetchall()
    conn.commit()
    for bill_id, source_key, raw_id, object_key in rows:
        counts["bills_with_page"] += 1
        code = str(source_key).split("/", 1)[0]
        try:
            links = fiscal_links(store.get(str(object_key)), code)
        except Exception as e:  # a missing object
            errors.append({"ref": str(source_key), "error": f"{type(e).__name__}: {e}"})
            continue
        if links:
            counts["bills_with_note"] += 1
        if dry_run or run_id is None:
            continue
        changed = write_fiscal_links(cur, SOURCE, links, bill_id, int(raw_id), run_id)
        counts["packages_written"] += changed
        conn.commit()
    return counts, errors


def run_fill(conn: Any, store: RawStore, *, dry_run: bool = False) -> RunResult:
    """One fill, as a `backfill` run of `md-mgaleg` (none when dry)."""
    if dry_run:
        counts, errors = fill(conn, store, None, dry_run=True)
        return RunResult(0, "dry_run", counts, errors)
    run_id = start_run(conn, SOURCE, MD, "backfill")
    try:
        counts, errors = fill(conn, store, run_id)
    except Exception as e:
        conn.rollback()
        finish_run(conn, run_id, "failed", {}, [{"ref": "", "error": f"{type(e).__name__}: {e}"}])
        raise
    status = "partial" if errors else "succeeded"
    finish_run(conn, run_id, status, dict(counts), errors)
    return RunResult(run_id, status, counts, errors)
