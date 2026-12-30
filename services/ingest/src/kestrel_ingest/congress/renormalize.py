"""Re-normalize stored Congress bills from their raw BILLSTATUS payloads, quietly (decision 0400).

    python -m kestrel_ingest.congress.renormalize [--dry-run] [<congress> ...]

For each Congress bill the govinfo source holds (every Congress, or the ones named), the
command reads back the raw payload that last changed the bill (`core.bills.raw_object_id`,
the K-04 bulk zip or a live run's single BILLSTATUS file) from the raw store (R2 on the worker,
else KESTREL_RAW_DIR), checks it against its SHA-256, parses it again with today's
`congress.billstatus.parse_bill`, and compares the short title with the stored one. It never
fetches a source (AGENTS.md rule 3).

`--dry-run` prints how many short titles would change, and each change, and writes nothing.
The real run writes each bill whose short title changes through the shared normalizer as a
backfill (rule 5): no events, so no deliveries. It logs one backfill run, adapter
`congress-renormalize`, on the United States jurisdiction. A bill a live run rewrote after
this run read it (its raw object moved) is left alone. Bills whose short title stays the
same are not written.

Connects with KESTREL_NORMALIZER_DATABASE_URL, the one writer of core (rule 2). Production
runs it from the worker, and only when the owner approves.
"""

from __future__ import annotations

import hashlib
import sys
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from kestrel_ingest.backfill.seed import US
from kestrel_ingest.congress.billstatus import SOURCE, parse_bill, read_zip
from kestrel_ingest.pipeline.commit import write_snapshot
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runs import finish_run, start_run

ADAPTER = "congress-renormalize"
TIMEZONE = "America/New_York"

# Each govinfo bill with the raw object that last changed it, grouped by that object.
_BILLS = """
select b.id, k.source_key, b.identifier, s.identifier, b.short_title, b.raw_object_id,
       r.object_key, r.sha256
  from core.bills b
  join core.bill_source_ids k on k.bill_id = b.id and k.source = %s
  join core.sessions s on s.id = b.session_id
  join ingest.raw_objects r on r.id = b.raw_object_id
 where b.jurisdiction_id = %s and (%s or s.identifier = any(%s))
 order by b.raw_object_id, k.source_key
"""


@dataclass(frozen=True)
class Change:
    bill_id: str
    session: str
    identifier: str
    old: str | None
    new: str | None
    raw_object_id: int


@dataclass
class Result:
    counts: Counter[str] = field(default_factory=Counter)
    changes: list[Change] = field(default_factory=list)
    run_id: int | None = None


def _members(body: bytes) -> Iterator[bytes]:
    """The BILLSTATUS files in one raw payload: every member of a bulk zip, or the file."""
    if body[:2] == b"PK":
        for _, xml in read_zip(body):
            yield xml
    else:
        yield body


def _people(conn: Any) -> dict[str, str]:
    cur = conn.cursor()
    cur.execute("select bioguide_id, id from core.people where bioguide_id is not null")
    out = {r[0]: str(r[1]) for r in cur.fetchall()}
    conn.commit()
    return out


def _write(conn: Any, snap: Any, change: Change, run_id: int) -> bool:
    """Write one bill as a backfill unless a later run moved its raw object; commit."""
    cur = conn.cursor()
    cur.execute("select raw_object_id from core.bills where id = %s for update", (change.bill_id,))
    row = cur.fetchone()
    if row is None or row[0] != change.raw_object_id:
        conn.rollback()
        return False
    try:
        write_snapshot(
            conn,
            snap,
            run_id=run_id,
            run_kind="backfill",
            raw_object_id=change.raw_object_id,
            timezone=TIMEZONE,
        )
    except Exception:
        conn.rollback()
        raise
    conn.commit()
    return True


def run(
    conn: Any,
    store: RawStore,
    congresses: list[str],
    *,
    today: date,
    dry_run: bool = False,
) -> Result:
    result = Result()
    cur = conn.cursor()
    cur.execute(_BILLS, (SOURCE, US, not congresses, congresses))
    rows = cur.fetchall()
    conn.commit()
    by_raw: dict[int, list[tuple[Any, ...]]] = {}
    for r in rows:
        by_raw.setdefault(int(r[5]), []).append(tuple(r))
    people = _people(conn)
    if not dry_run:
        result.run_id = start_run(conn, ADAPTER, US, "backfill")
    errors: list[dict[str, str]] = []
    try:
        for raw_id, bills in by_raw.items():
            result.counts["bills"] += len(bills)
            object_key, sha = str(bills[0][6]), bytes(bills[0][7])
            try:
                body = store.get(object_key)
            except Exception as exc:  # gone from the store: report, never crawl again
                result.counts["raw_missing"] += len(bills)
                errors.append({"ref": f"raw {raw_id}", "error": f"{type(exc).__name__}: {exc}"})
                continue
            if hashlib.sha256(body).digest() != sha:
                result.counts["raw_mismatch"] += len(bills)
                errors.append({"ref": f"raw {raw_id}", "error": "SHA-256 differs"})
                continue
            wanted = {str(b[1]): b for b in bills}
            found: set[str] = set()
            for xml in _members(body):
                try:
                    snap = parse_bill(xml, today, people)
                except Exception as exc:
                    if len(wanted) == 1:  # a single-bill payload: that bill failed to parse
                        result.counts["parse_failed"] += 1
                        errors.append({"ref": f"raw {raw_id}", "error": str(exc)})
                    continue
                bill = wanted.get(snap.source_key)
                if bill is None:
                    continue
                found.add(snap.source_key)
                if snap.short_title == bill[4]:
                    result.counts["unchanged"] += 1
                    continue
                change = Change(
                    str(bill[0]), str(bill[3]), str(bill[2]), bill[4], snap.short_title, raw_id
                )
                result.changes.append(change)
                result.counts["short_title_changed"] += 1
                if dry_run:
                    continue
                try:
                    written = _write(conn, snap, change, result.run_id or 0)
                except Exception as exc:  # _write rolled back: this bill only
                    result.counts["write_failed"] += 1
                    ref = f"{change.session} {change.identifier}"
                    errors.append({"ref": ref, "error": f"{type(exc).__name__}: {exc}"})
                    continue
                result.counts["bills_written" if written else "moved_on"] += 1
            result.counts["not_in_payload"] += len(set(wanted) - found)
    except BaseException as exc:
        if result.run_id is not None:
            conn.rollback()
            errors.append({"ref": "run", "error": f"{type(exc).__name__}: {exc}"})
            finish_run(conn, result.run_id, "failed", dict(result.counts), errors)
            conn.commit()
        raise
    if result.run_id is not None:
        status = "partial" if errors else "succeeded"
        finish_run(conn, result.run_id, status, dict(result.counts), errors)
        conn.commit()
    return result


def main(argv: list[str] | None = None) -> int:
    from kestrel_ingest.congress.live import _normalizer_url, _store, eastern_today
    from kestrel_ingest.db import connect

    args = sys.argv[1:] if argv is None else argv
    dry_run = "--dry-run" in args
    congresses = [a for a in args if not a.startswith("--")]
    if not all(c.isdigit() for c in congresses) or len(congresses) + dry_run != len(args):
        print("usage: renormalize [--dry-run] [<congress> ...]", file=sys.stderr)
        return 2
    conn = connect(_normalizer_url())
    try:
        result = run(conn, _store(), congresses, today=eastern_today(), dry_run=dry_run)
    finally:
        conn.close()
    for c in result.changes:
        print(f"{c.session} {c.identifier}: {c.old!r} -> {c.new!r}")
    label = "dry run" if dry_run else f"run {result.run_id}"
    print(
        f"{label}: {result.counts['short_title_changed']} short titles change; "
        f"{dict(result.counts)}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
