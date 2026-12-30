"""Fetch, once, the bill page that names a bill's fiscal notes, for the bills an adapter read
before it fetched that page itself (K-478, decision 0530).

    python -m kestrel_ingest.fiscal.page_fill <adapter source> [--limit N] [--dry-run]

The Michigan and Ohio adapters now read, with each bill, the page that lists its fiscal notes
(Michigan's bill page, Ohio's documents page). They read a bill again only when it changes, so
the bills they already hold would wait months for their notes. For each held bill whose page the
raw store does not hold yet, this fetches the page through the shared client (robots.txt, the
per-host pace shared by every worker, the rule 13 User-Agent), stores it with its
`ingest.raw_objects` row (rule 3), and then writes every held bill's links from the stored pages
through `link_fill.fill` (`commit.write_fiscal_links`). It is one `backfill` run of the adapter:
no events (rule 5). A page already stored is never fetched again, so a second run fetches
nothing and writes nothing. `--limit` caps the pages fetched in one run (the rest wait for the
next); `--dry-run` fetches nothing, writes nothing, and opens no run.

The same command gives the notes to the bills Open States holds in the adapter's jurisdiction
(decision 0541): a reader that declares `link_fill.OpenStatesBills` names the current session's
Open States bills of the types its office writes notes on as the adapter would, and its `pages`
lists their pages with the adapter's own. Each page is stored under the adapter's source and the
URL its reader looks up, and the links go against the bill Open States wrote. A module's
`page_error` names a fetched page that is not the page it reads (such as a firewall's 200
bot-check page, decision 0542): still stored (rule 3), an error for that bill alone, and asked for
again by the next run.
"""

from __future__ import annotations

import argparse
import importlib
import sys
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from kestrel_ingest.fiscal import link_fill
from kestrel_ingest.pipeline.adapter import RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import finish_run, start_run, store_raw

MODULE = "kestrel_ingest.fiscal.page_fill"

# Adapter source -> the module whose `pages(conn)` lists (source key, page URL) of its bills. A
# module that sets `PAGES_FROM_STORE` is called `pages(conn, store)`: Virginia finds the
# LegislationID each page needs in the history answers the raw store holds (decision 0544).
PAGES: dict[str, str] = {
    "mi-legislature": "kestrel_ingest.adapters.mi_legislature.fiscal",
    "oh-solar": "kestrel_ingest.adapters.oh_solar.fiscal",
    # Decision 0541 (K-489) from here on: the bills Open States holds (`OpenStatesBills`).
    "ia-legis": "kestrel_ingest.adapters.ia_legis.fiscal",
    "il-ilga": "kestrel_ingest.adapters.il_ilga.fiscal",
    "id-legislature": "kestrel_ingest.adapters.id_legislature.fiscal",
    # Decision 0544 (K-494): Virginia's term and special sessions; its pages need the raw store.
    "va-lis": "kestrel_ingest.adapters.va_lis.fiscal",
}


def missing(conn: Any, source: str, store: RawStore | None = None) -> list[tuple[str, str]]:
    """(source key, URL) of the held bills whose page the raw store does not hold. With the store,
    a stored page the module's `page_error` refuses (a firewall's 200 bot-check page in place of
    the bill's, decision 0542) counts as missing, so the next run asks for it again."""
    module = importlib.import_module(PAGES[source])
    check: Callable[[bytes], str | None] | None = getattr(module, "page_error", None)
    if getattr(module, "PAGES_FROM_STORE", False):
        if store is None:
            raise ValueError(f"{source}: its page list reads the raw store")
        listed: list[tuple[str, str]] = module.pages(conn, store)
    else:
        listed = module.pages(conn)
    out = []
    cur = conn.cursor()
    for key, url in listed:
        raw = link_fill.latest_raw(cur, source, url)
        if raw is None:
            out.append((key, url))
        elif check is not None and store is not None and _refused(store, raw[1], check):
            out.append((key, url))
    conn.commit()
    return out


def _refused(store: RawStore, object_key: str, check: Callable[[bytes], str | None]) -> bool:
    try:
        return check(store.get(object_key)) is not None
    except Exception:  # noqa: BLE001 - a page the store lost is fetched again
        return True


def fetch(
    conn: Any,
    client: Any,
    store: RawStore,
    source: str,
    run_id: int,
    todo: list[tuple[str, str]],
    counts: Counter[str],
    errors: list[dict[str, str]],
) -> None:
    # A module may name a fetched page that is not the one it reads (`page_error`).
    check: Callable[[bytes], str | None] | None = getattr(
        importlib.import_module(PAGES[source]), "page_error", None
    )
    for key, url in todo:
        try:
            resp = client.get(url)
        except Exception as e:  # a network error: this bill waits for the next run
            errors.append({"ref": key, "error": f"{type(e).__name__}: {e}"})
            continue
        counts["requests"] += 1
        if resp.status != 200:
            errors.append({"ref": key, "error": f"{url}: HTTP {resp.status}"})
            continue
        # Stored first (rule 3) under the URL asked for, the one the reader looks up.
        part = RawPart("page", url, datetime.now(UTC), resp.status, resp.media_type, resp.body)
        store_raw(conn, store, run_id, RawObject(RawRef(source, key), (part,)))
        counts["pages_fetched"] += 1
        bad = check(resp.body) if check is not None else None
        if bad is not None:  # its reader finds no notes on it; the next run asks for it again
            errors.append({"ref": key, "error": f"{url}: {bad}"})


def run_page_fill(
    conn: Any,
    client: Any,
    store: RawStore,
    source: str,
    *,
    limit: int | None = None,
    dry_run: bool = False,
) -> RunResult:
    todo = missing(conn, source, store)
    counts: Counter[str] = Counter(pages_missing=len(todo))
    todo = todo[:limit] if limit is not None else todo
    reader = link_fill.reader(source)
    if dry_run:
        return RunResult(0, "dry_run", counts, [])
    run_id = start_run(conn, source, reader.jurisdiction_id, "backfill")
    errors: list[dict[str, str]] = []
    try:
        fetch(conn, client, store, source, run_id, todo, counts, errors)
        written, fill_errors = link_fill.fill(conn, store, reader, run_id)
    except Exception as e:
        conn.rollback()
        finish_run(conn, run_id, "failed", dict(counts), [{"ref": "", "error": f"{e}"}])
        raise
    counts.update(written)
    # A bill whose page is still missing is in `errors` already, or waits past --limit; a bill
    # whose fetched page was wrong is in `errors` once, not again for its reader's refusal.
    # A reader that names a page by its URL (Virginia's) reports it under the URL.
    failed = {e["ref"] for e in errors}
    failed |= {url for key, url in todo if key in failed}
    errors += [e for e in fill_errors if "no stored" not in e["error"] and e["ref"] not in failed]
    status = "partial" if errors else "succeeded"
    finish_run(conn, run_id, status, dict(counts), errors)
    return RunResult(run_id, status, counts, errors)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog=f"python -m {MODULE}")
    parser.add_argument("source", choices=sorted(PAGES))
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    from kestrel_ingest.db import connect
    from kestrel_ingest.fast import live as fast
    from kestrel_ingest.http import PoliteClient, live_user_agent

    conn = connect(fast.normalizer_url())
    try:
        result = run_page_fill(
            conn,
            PoliteClient(live_user_agent()),
            fast.raw_store(),
            args.source,
            limit=args.limit,
            dry_run=args.dry_run,
        )
    finally:
        conn.close()
    label = "dry run" if args.dry_run else f"run {result.run_id}"
    print(f"{label} {args.source} fiscal page fill: {result.status} {dict(result.counts)}")
    for e in result.errors[:20]:
        print(f"  {e['ref']}: {e['error']}", file=sys.stderr)
    return 0 if result.status in ("succeeded", "dry_run") else 1


if __name__ == "__main__":
    # Run the copy the adapters import (`python -m` runs this file as a second module, `__main__`,
    # with its own copies of every class; decision 0530, after K-468's link_fill failure).
    sys.exit(importlib.import_module(MODULE).main(sys.argv[1:]))
