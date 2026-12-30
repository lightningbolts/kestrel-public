"""South Carolina's fiscal impact statements, as links (K-477, decision 0529).

    python -m kestrel_ingest.adapters.sc_statehouse.fiscal [--limit N] [--dry-run]

The Revenue and Fiscal Affairs Office writes a Statement of Estimated Fiscal Impact for a bill's
introduced and amended versions. The Legislative Services Agency lists every statement of a bill
on one page, `www.scstatehouse.gov/fiscalimpact.php?type=BILL&session=<n>&bill_number=<n>`
("Fiscal Impact Statement History": a row per statement, with the time it was posted and a link
to the PDF under `/sess126_2025-2026/fiscalimpactstatements/`). robots.txt disallows only
`/query`, `/votehistory`, `/dashboard/` and image folders, so the page is allowed.

The status activity report the bill adapter reads links that page ("View Fiscal Impact") for some
measures only: in the recorded May 2026 reports, H 4813 and S 1043 have statements and no link.
So the adapter's payloads are not enough, and this runner reads each bill's listing page itself:
per stored bill of the current biennium, those never checked, changed since their last check, or
not checked for `RECHECK_DAYS` (the Maine runner's order, `fiscal.states_live.due_bills`), up to
`--limit` a run. Every page is stored with its ingest.raw_objects row before it is parsed (rule
3), through the shared per-host pacing of `PoliteClient` (rule 12) with the bot User-Agent (rule
13). Each statement is a link-only package (decision 0301), keyed by the session and the file
name ('126/H3021 2026-04-29 amended') and labeled by the version it costs ('Amended 2026-04-29').
The listing writes through `commit.write_fiscal_links` under this runner's own adapter name, so
the bill adapter's commits never remove its links, and it writes no event (rule 5). A session's
runs are backfills until one finds nothing more due; later runs are live, still with no event.
`--dry-run` counts the bills due and fetches nothing.
"""

from __future__ import annotations

import argparse
import html
import re
import sys
from collections import Counter
from collections.abc import Iterable
from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.sc_statehouse.parse import (
    SC,
    TZ,
    WWW,
    ShapeChanged,
    session_identifier,
    session_number,
    session_year,
)
from kestrel_ingest.fast.live import part_of
from kestrel_ingest.fiscal.states_live import Source, due_bills
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import finish_run, load_cursor, save_cursor, start_run, store_raw
from kestrel_ingest.snapshot import FiscalLinkSnap

ADAPTER = "sc-rfa-fiscal-notes"  # ingest.runs.adapter, and the raw objects' source
LISTING = Source("sc-rfa", ADAPTER, "sc", TZ)
DEFAULT_LIMIT = 400
MODULE = "kestrel_ingest.adapters.sc_statehouse.fiscal"


def fiscal_url(year: int, number: int) -> str:
    return f"{WWW}/fiscalimpact.php?type=BILL&session={session_number(year)}&bill_number={number}"


_HEADER = re.compile(r"Fiscal Impact Statement History:\s*[HS]\s*\d+\s*-\s*Session (\d+)")
_FOUND = re.compile(r"Searching: All Fiscal Impact Statements - found (\d+)")
_NONE = "No Fiscal Impact Statements Returned"
_ROW = re.compile(
    r"<tr[^>]*>\s*<td[^>]*>(?P<when>[^<]*)</td>\s*<td[^>]*>\s*"
    r'<a href="(?P<path>/sess\d+_\d{4}-\d{4}/fiscalimpactstatements/(?P<file>[^"/]+)\.pdf)"'
    r"[^>]*>(?P<text>[^<]*)</a>",
    re.I,
)
_LABEL = re.compile(r"^[HS]\d+\s+(?P<day>\d{4}-\d{2}-\d{2})\s+(?P<what>.+)$")


def _text(fragment: str) -> str:
    return " ".join(html.unescape(fragment).replace("\xa0", " ").split())


def fiscal_links(page: bytes) -> tuple[FiscalLinkSnap, ...]:
    """Every statement the listing page names, newest first as the page lists them."""
    body = page.decode("utf-8", errors="replace")
    header = _HEADER.search(body)
    if header is None:
        raise ShapeChanged("fiscal impact page: no statement history heading")
    if _NONE in body:
        return ()
    found = _FOUND.search(body)
    if found is None:
        raise ShapeChanged("fiscal impact page: no statement count")
    out: dict[str, FiscalLinkSnap] = {}
    for m in _ROW.finditer(body):
        key = f"{header[1]}/{html.unescape(m['file'])}"
        text = _text(m["text"])
        label = _LABEL.match(text)
        when = _text(m["when"]).split(" ")[0]
        try:
            posted: date | None = datetime.strptime(when, "%m/%d/%Y").date()
        except ValueError:
            posted = None
        out.setdefault(
            key,
            FiscalLinkSnap(
                source="sc-rfa",
                source_key=key,
                title="Statement of Estimated Fiscal Impact",
                url=WWW + quote(html.unescape(m["path"])),
                version_key=f"{label['what'].capitalize()} {label['day']}" if label else text,
                published_on=posted,
            ),
        )
    if len(out) != int(found[1]):
        raise ShapeChanged(f"fiscal impact page says {found[1]} statements, lists {len(out)}")
    return tuple(out.values())


def run(
    conn: Any,
    client: Any,
    store: RawStore,
    *,
    limit: int = DEFAULT_LIMIT,
    now: datetime | None = None,
    dry_run: bool = False,
) -> RunResult:
    """One read of the current biennium's due bills. Returns the finished run (run id 0 when
    dry)."""
    from kestrel_ingest.pipeline.commit import write_fiscal_links

    now = now or datetime.now(UTC)
    year = session_year(now.astimezone(ZoneInfo(TZ)).date())
    session = session_identifier(year)
    cur = conn.cursor()
    due, more = due_bills(cur, LISTING, session, lambda _t, n: fiscal_url(year, n), limit, now)
    conn.commit()
    counts: Counter[str] = Counter(due=len(due), more_due=int(more))
    errors: list[dict[str, str]] = []
    if dry_run:
        return RunResult(0, "dry_run", counts, errors)
    cursor = load_cursor(conn, ADAPTER, SC)
    seen = dict(cursor.value.get("sessions", {}))
    first = seen.get(session, {}).get("first_read_on")
    run_id = start_run(conn, ADAPTER, SC, "live" if first else "backfill")
    try:
        for bill_id, url in due:
            try:
                resp = client.get(url)
            except Exception as e:  # due again next run
                errors.append({"ref": url, "error": f"{type(e).__name__}: {e}"})
                continue
            part = part_of("fiscal", resp)
            raw_id = store_raw(conn, store, run_id, RawObject(RawRef(ADAPTER, url), (part,)))
            counts["fetched"] += 1
            if resp.status != 200:
                errors.append({"ref": url, "error": f"HTTP {resp.status}"})
                continue
            try:
                links = fiscal_links(resp.body)
            except ShapeChanged as e:
                errors.append({"ref": url, "error": str(e)})
                continue
            if links:
                counts["bills_with_note"] += 1
            counts["packages_written"] += write_fiscal_links(
                cur, ADAPTER, links, bill_id, raw_id["fiscal"], run_id
            )
            conn.commit()
        if not first and not more and not errors:
            seen[session] = {"first_read_on": now.astimezone(ZoneInfo(TZ)).date().isoformat()}
            save_cursor(conn, ADAPTER, SC, Cursor({**cursor.value, "sessions": seen}))
    except Exception as e:
        conn.rollback()
        errors.append({"ref": "", "error": f"{type(e).__name__}: {e}"})
        finish_run(conn, run_id, "failed", dict(counts), errors)
        raise
    status = "partial" if errors else "succeeded"
    finish_run(conn, run_id, status, dict(counts), errors)
    return RunResult(run_id, status, counts, errors)


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog=f"python -m {MODULE}")
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(list(argv) if argv is not None else None)

    from kestrel_ingest.db import connect
    from kestrel_ingest.fast import live as fast
    from kestrel_ingest.http import PoliteClient, live_user_agent

    conn = connect(fast.normalizer_url())
    try:
        client = None if args.dry_run else PoliteClient(live_user_agent())
        result = run(conn, client, fast.raw_store(), limit=args.limit, dry_run=args.dry_run)
    finally:
        conn.close()
    label = "dry run" if args.dry_run else f"run {result.run_id}"
    print(f"{label} {ADAPTER}: {result.status} {dict(result.counts)}", flush=True)
    for e in result.errors[:20]:
        print(f"  {e['ref']}: {e['error']}", file=sys.stderr)
    return 0 if result.status in ("succeeded", "dry_run") else 1


if __name__ == "__main__":
    # Run the copy the rest of Kestrel imports, so its classes are one set (`python -m` runs this
    # file as a second module, `__main__`; decision 0521's link fill failed that way).
    import importlib

    sys.exit(importlib.import_module(MODULE).main())
