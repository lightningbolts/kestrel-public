"""Reload Hawaii's stored measure pages with floor-vote casts (K-355, decision 0426).

    python -m kestrel_ingest.adapters.hi_capitol.reload [--year 2026] [--dry-run] [--no-fetch]

Before K-355 a Hawaii floor vote had no member casts: a Senate floor vote kept its printed
counts only, and a House floor vote (which prints no aye count) was not stored. The parser now
fills the ayes from the roster (`roster.Roster`). This reload gives the stored bills those votes,
as one `backfill` run, so it writes no `core.bill_events` rows and no deliveries (rule 5):

1. For every bill `hi-capitol` holds in the session `--year`, it takes the newest stored copy
   of the bill's measure page from `ingest.raw_objects`, reads it back from the raw store and
   checks its SHA-256 (rule 3: a parser change never forces a new crawl). It parses that copy
   with the roster and commits it against the same raw object. A bill whose content does not
   change writes nothing (rule 4), so a second reload changes nothing.
2. Only a bill with no readable stored page is fetched again, at 1 request per second with the
   Kestrel User-Agent, stored raw first. `--no-fetch` leaves those bills out.

`--dry-run` reads and parses, commits nothing, and prints what it would do: the bills, those to
fetch, and the floor lines given casts or left without them.

Settings: KESTREL_NORMALIZER_DATABASE_URL, R2_* (else KESTREL_RAW_DIR), and for a fetch
KESTREL_BOT_DOMAIN and SCRAPER_CONTACT_EMAIL.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from kestrel_ingest.adapters.hi_capitol import endpoints
from kestrel_ingest.adapters.hi_capitol.live import MeasureAdapter
from kestrel_ingest.adapters.hi_capitol.parse import (
    HI,
    SOURCE,
    TZ,
    NotAMeasure,
    floor_lines,
    parse_measure,
)
from kestrel_ingest.adapters.hi_capitol.roster import Roster, load_roster
from kestrel_ingest.fast.live import Fetcher
from kestrel_ingest.pipeline.commit import commit_snapshot
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import run_refs
from kestrel_ingest.pipeline.runs import finish_run, start_run
from kestrel_ingest.snapshot import BillSnapshot


@dataclass(frozen=True)
class Stored:
    raw_object_id: int
    body: bytes


@dataclass
class ReloadResult:
    run_id: int | None
    counts: Counter[str] = field(default_factory=Counter)
    errors: list[dict[str, str]] = field(default_factory=list)


def measures(conn: Any, year: int) -> list[tuple[str, int]]:
    """The measures `hi-capitol` holds for the session year: [('HB', 328), ...]."""
    cur = conn.cursor()
    cur.execute(
        "select source_key from core.bill_source_ids where source = %s and source_key like %s",
        (SOURCE, f"{year}/%"),
    )
    out = []
    for (key,) in cur.fetchall():
        kind, _, number = str(key).split("/", 1)[1].partition(" ")
        if kind in endpoints.MEASURE_TYPES and number.isdigit():
            out.append((kind, int(number)))
    conn.commit()
    return sorted(set(out))


def stored_pages(conn: Any, store: RawStore, urls: list[str]) -> dict[str, Stored]:
    """The newest stored 200 of each URL whose body the store gives back with its SHA-256."""
    if not urls:
        return {}
    cur = conn.cursor()
    cur.execute(
        "select distinct on (url) url, id, sha256, object_key from ingest.raw_objects"
        " where source = %s and url = any(%s) and http_status = 200"
        " order by url, fetched_at desc, id desc",
        (SOURCE, urls),
    )
    rows = cur.fetchall()
    conn.commit()
    held: dict[str, Stored] = {}
    for url, raw_id, sha, key in rows:
        try:
            body = store.get(key)
        except Exception:  # gone from the store: fetched again
            continue
        if hashlib.sha256(body).digest() == bytes(sha):
            held[str(url)] = Stored(int(raw_id), body)
    return held


def _tally_floor(snap: BillSnapshot, counts: Counter[str]) -> None:
    """Count the snapshot's floor lines given casts and those left without them."""
    lines = floor_lines(snap)
    filled = {
        (v.chamber_id, v.voted_on, v.motion)
        for v in snap.votes
        if v.casts and v.motion_kind != "committee"
    }
    for chamber_id, on, motion in lines:
        prefix = "house" if chamber_id == "hi-lower" else "senate"
        counts[
            f"{prefix}_filled" if (chamber_id, on, motion) in filled else f"{prefix}_unfilled"
        ] += 1


def reload(
    conn: Any,
    store: RawStore,
    client: Fetcher | None,
    *,
    year: int,
    dry_run: bool = False,
    members: Roster | None = None,
) -> ReloadResult:
    """One backfill run over the session's stored measure pages (module docstring). With no
    `client`, bills with no readable stored page are left out and counted."""
    roster = members if members is not None else load_roster(conn)
    wanted = measures(conn, year)
    urls = {endpoints.measure(year, t, n): (t, n) for t, n in wanted}
    held = stored_pages(conn, store, list(urls))
    result = ReloadResult(None if dry_run else start_run(conn, SOURCE, HI, "backfill"))
    counts = result.counts
    counts["bills"] = len(wanted)
    to_fetch: list[str] = []
    try:
        for url, (kind, number) in urls.items():
            page = held.get(url)
            if page is None:
                to_fetch.append(f"{kind}{number}")
                continue
            key = f"{year}/{kind}{number}"
            try:
                snap = parse_measure(page.body, kind, number, year, roster)
            except NotAMeasure as e:
                to_fetch.append(f"{kind}{number}")
                result.errors.append({"ref": key, "error": f"stored page: {e}"})
                continue
            _tally_floor(snap, counts)
            if dry_run:
                counts["stored"] += 1
                continue
            try:
                done = commit_snapshot(
                    conn,
                    snap,
                    run_id=result.run_id,  # type: ignore[arg-type]
                    run_kind="backfill",
                    raw_object_id=page.raw_object_id,
                    timezone=TZ,
                )
            except Exception as e:  # one bad bill must not stop the reload
                conn.rollback()
                result.errors.append({"ref": key, "error": f"{type(e).__name__}: {e}"})
                continue
            counts["changed" if done.changed else "unchanged"] += 1
            counts["events"] += done.recorded
        counts["to_fetch"] = len(to_fetch)
        if to_fetch and client is not None and not dry_run:
            adapter = MeasureAdapter(client, year, roster)
            fetched = run_refs(
                conn,
                adapter,
                store,
                result.run_id,  # type: ignore[arg-type]
                "backfill",
                [adapter.ref(k) for k in to_fetch],
                timezone=TZ,
            )
            for name, n in fetched.counts.items():
                counts[f"fetched_{name}"] += n
            result.errors.extend(fetched.errors)
            result.errors.extend({"ref": s, "error": "not a measure"} for s in adapter.skipped)
        elif to_fetch:
            result.errors.extend(
                {"ref": k, "error": "no stored page; not fetched"} for k in to_fetch
            )
    except BaseException as e:
        conn.rollback()
        if result.run_id is not None:
            err = [*result.errors, {"ref": "", "error": f"{type(e).__name__}: {e}"}]
            finish_run(conn, result.run_id, "failed", dict(counts), err)
        raise
    if result.run_id is not None:
        status = "partial" if result.errors else "succeeded"
        finish_run(conn, result.run_id, status, dict(counts), result.errors)
    return result


def main(argv: list[str]) -> int:
    from kestrel_ingest.db import connect
    from kestrel_ingest.fast.live import normalizer_url, raw_store
    from kestrel_ingest.http import PoliteClient, live_user_agent
    from kestrel_ingest.lease import LeasedConnection

    parser = argparse.ArgumentParser(prog="python -m kestrel_ingest.adapters.hi_capitol.reload")
    parser.add_argument("--year", type=int, default=date.today().year)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--no-fetch", action="store_true")
    args = parser.parse_args(argv)
    client = None if args.no_fetch or args.dry_run else PoliteClient(live_user_agent())
    url = normalizer_url()
    conn = LeasedConnection(lambda: connect(url))
    try:
        result = reload(conn, raw_store(), client, year=args.year, dry_run=args.dry_run)
    finally:
        conn.close()
    label = "dry run" if args.dry_run else f"run {result.run_id}"
    print(f"{label} {SOURCE} reload {args.year}: {dict(sorted(result.counts.items()))}")
    for error in result.errors:
        print(f"  {error['ref']}: {error['error']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
