"""Read OFM's fiscal note list and new packages' PDFs (K-94, decision 0112).

    python -m kestrel_ingest.fiscal.live [--biennium 2025-26] [--pdf-limit N]
    python -m kestrel_ingest.fiscal.live --reparse N

Each biennium read is one ingest.runs row. A run posts the search for the biennium's whole list
(one request), stores the answer with its ingest.raw_objects row before parsing (rule 3), and
writes only the packages that are new or changed (rule 4). Then it reads the PDFs of up to
--pdf-limit packages not yet read, newest first (default 300), at 1 request per second, storing
each PDF before it is parsed.

The first read of a biennium is a backfill run: it writes packages and notes but no events
(rule 5). After it, a package that appears on a later read gets one fiscal_note.added event,
unless it was published before that first read or more than RECENT_DAYS before the run (a
package found late, say for a bill stored late, is history). The cursor in ingest.cursors
holds each biennium's first read day.

The worker runs this daily for the current biennium, and for the one before it during the first
RECENT_BIENNIUM_DAYS of a new one. --reparse re-reads the N newest stored PDFs from object
storage with no fetch, for a parser fix.
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Iterable
from datetime import date, datetime, timedelta
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from kestrel_ingest.backfill.rawstore import RawStore, object_key, record_raw
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.fiscal import store
from kestrel_ingest.fiscal.listing import (
    FORM_TYPE,
    SEARCH_URL,
    SOURCE,
    TZ,
    ListingError,
    Package,
    biennium_of,
    parse_listing,
    search_body,
    search_ref,
)
from kestrel_ingest.fiscal.pdf import parse_package
from kestrel_ingest.http import Response
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.commit import record_fiscal_note_added
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

WA = store.WA
DEFAULT_PDF_LIMIT = 300
RECENT_DAYS = 3  # a new package published longer ago than this is history: no event
RECENT_BIENNIUM_DAYS = 90  # the old biennium is still read this long into a new one


class Client(Protocol):
    def get(self, url: str) -> Response: ...
    def post(self, url: str, body: bytes, content_type: str) -> Response: ...


def today() -> date:
    return datetime.now(ZoneInfo(TZ)).date()


def bienniums(day: date) -> list[str]:
    """The bienniums a daily run reads: the current one, and the one before it early on."""
    current = biennium_of(day)
    start = date(int(current[:4]), 1, 1)
    if (day - start).days < RECENT_BIENNIUM_DAYS:
        return [current, biennium_of(start - timedelta(days=1))]
    return [current]


def _event_payload(pkg: Package) -> dict[str, Any]:
    return {
        "package_id": pkg.package_id,
        "status": pkg.status,
        "version_key": pkg.version_key,
        "proposed": pkg.proposed,
        "amendment": pkg.amendment,
        "title": pkg.title,
        "url": pkg.url,
    }


def load_listing(
    conn: Any,
    run: Run,
    client: Client,
    raw_store: RawStore,
    biennium: str,
    first_read: date | None,
    day: date,
) -> bool:
    """Read the biennium's list and write its packages. Returns whether the list was read."""
    resp = client.post(SEARCH_URL, search_body(biennium), FORM_TYPE)
    raw = record_raw(
        conn,
        raw_store,
        run.id,
        SOURCE,
        search_ref(biennium),
        resp.body,
        resp.status,
        resp.media_type,
    )
    conn.commit()
    run.counts["fetched"] += 1
    if resp.status != 200:
        run.error(search_ref(biennium), f"HTTP {resp.status}")
        return False
    try:
        listing = parse_listing(resp.body, biennium)
    except ListingError as e:
        run.error(search_ref(biennium), str(e))
        return False
    for where, why in listing.errors:
        run.error(f"package {where}", why)
    run.counts["listed"] += len(listing.packages)
    silent_before = None if first_read is None else max(first_read, day - timedelta(RECENT_DAYS))
    cur = conn.cursor()
    for pkg in listing.packages:
        with run.item(f"package {pkg.package_id}"):
            found = store.find_bill(cur, pkg)
            if found is None:
                run.counts["no_bill"] += 1
                continue
            bill_id, version_id = found
            outcome = store.upsert_package(cur, pkg, bill_id, version_id, raw.id, run.id)
            run.counts[outcome] += 1
            if outcome != "added" or run.is_backfill or silent_before is None:
                continue
            if pkg.published_on < silent_before:
                run.counts["history"] += 1
                continue
            event = record_fiscal_note_added(
                cur, bill_id, pkg.package_id, pkg.published_on, _event_payload(pkg), run.id
            )
            run.counts["events"] += event is not None
    if listing.packages and not listing.errors:
        # Only a complete list says a package is gone.
        listed = [p.package_id for p in listing.packages]
        run.counts["removed"] += store.mark_removed(cur, biennium, listed, run.id)
    conn.commit()
    return True


def load_pdfs(
    conn: Any, run: Run, client: Client, raw_store: RawStore, biennium: str, limit: int
) -> None:
    """Read and parse the PDFs of up to `limit` packages not yet read, newest first."""
    cur = conn.cursor()
    for package_id, url in store.due_pdfs(cur, biennium, limit):
        try:
            resp = client.get(url)
        except Exception as err:  # one bad fetch must not stop the run; the PDF stays due
            run.error(url, f"{type(err).__name__}: {err}")
            continue
        raw = record_raw(
            conn, raw_store, run.id, SOURCE, url, resp.body, resp.status, resp.media_type
        )
        conn.commit()  # stored before it is parsed (rule 3)
        run.counts["pdf_fetched"] += 1
        with run.item(url):
            if resp.status == 404:
                store.set_failed(cur, package_id, run.id)
                run.counts["pdf_failed"] += 1
            elif resp.status != 200:
                run.error(url, f"HTTP {resp.status}")  # stays due for the next run
            else:
                notes = parse_package(resp.body)
                key = object_key(raw.sha256.hex())
                status = store.set_notes(cur, package_id, notes, raw.id, key, run.id)
                run.counts[f"pdf_{status}"] += 1
                run.counts["notes"] += len(notes.notes)
        conn.commit()


def reparse(conn: Any, run: Run, raw_store: RawStore, limit: int) -> None:
    """Parse the newest stored PDFs again, from object storage (no fetch)."""
    cur = conn.cursor()
    for package_id, raw_id in store.stored_pdfs(cur, limit):
        with run.item(f"package {package_id}"):
            cur.execute("select object_key from ingest.raw_objects where id = %s", (raw_id,))
            key = str(cur.fetchone()[0])
            notes = parse_package(raw_store.get(key))
            status = store.set_notes(cur, package_id, notes, raw_id, key, run.id)
            run.counts[f"pdf_{status}"] += 1
        conn.commit()


def run_biennium(
    conn: Any,
    client: Client,
    raw_store: RawStore,
    biennium: str,
    *,
    pdf_limit: int = DEFAULT_PDF_LIMIT,
    day: date | None = None,
) -> Run:
    """One biennium's read: the list, then due PDFs. Returns the finished run."""
    day = day or today()
    cursor = load_cursor(conn, SOURCE, WA)
    seen: dict[str, Any] = dict(cursor.value.get("bienniums", {}))
    first = seen.get(biennium, {}).get("first_read_on")
    first_read = date.fromisoformat(first) if first else None
    run = Run(conn, SOURCE, "live" if first_read else "backfill", WA)
    conn.commit()
    status = None
    try:
        if load_listing(conn, run, client, raw_store, biennium, first_read, day):
            if first_read is None:
                seen[biennium] = {"first_read_on": day.isoformat()}
                save_cursor(conn, SOURCE, WA, Cursor({**cursor.value, "bienniums": seen}))
            load_pdfs(conn, run, client, raw_store, biennium, pdf_limit)
        else:
            status = "failed"
    except BaseException as err:
        conn.rollback()
        run.error("run", f"{type(err).__name__}: {err}")
        status = "failed"
        if not isinstance(err, Exception):
            raise
    finally:
        run.finish(status)
        conn.commit()
    return run


def _report(run: Run, label: str) -> None:
    print(
        f"run {run.id} {SOURCE} {label} ({run.kind}): {dict(run.counts)} errors={len(run.errors)}"
    )
    for e in run.errors[:20]:
        print(f"  {e['where']}: {e['message']}", file=sys.stderr)


def _roll_up(conn: Any) -> None:
    """Rewrite the session fiscal roll-ups from the notes just stored (K-66)."""
    from kestrel_ingest.fiscal.rollup import write_sessions

    print(f"fiscal_rollup_lines={write_sessions(conn)}", flush=True)


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m kestrel_ingest.fiscal.live")
    parser.add_argument("--biennium", action="append", help="'2025-26'; default: the current one")
    parser.add_argument("--pdf-limit", type=int, default=DEFAULT_PDF_LIMIT)
    parser.add_argument("--reparse", type=int, metavar="N", help="re-parse N stored PDFs only")
    args = parser.parse_args(list(argv) if argv is not None else None)

    from kestrel_ingest.backfill.db import connect
    from kestrel_ingest.backfill.rawstore import default_store

    conn = connect()
    raw_store = default_store()
    try:
        if args.reparse is not None:
            run = Run(conn, SOURCE, "live", WA)
            conn.commit()
            try:
                reparse(conn, run, raw_store, args.reparse)
            finally:
                run.finish()
                conn.commit()
            _report(run, "reparse")
            _roll_up(conn)
            return 0 if not run.errors else 1

        from kestrel_ingest.http import PoliteClient, live_user_agent

        client = PoliteClient(live_user_agent())
        worst = 0
        for biennium in args.biennium or bienniums(today()):
            run = run_biennium(conn, client, raw_store, biennium, pdf_limit=args.pdf_limit)
            _report(run, biennium)
            worst = max(worst, 1 if run.errors else 0)
        _roll_up(conn)
        return worst
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
