"""Read every Nevada hearing back to January 2025 (K-545).

    python -m kestrel_ingest.adapters.nv_nelis.hearings_backfill

NELIS lists a bill's hearings on its Overview tab, so the runner walks every bill of the session
tree and reads the Overview. Every hearing from `SINCE` on is written through the shared
committer as a backfill run: no events, no deliveries (rule 5).

It is resumable through its own cursor (`<source>:hearings-backfill`), which keeps the session
slugs, the bills found by each tree, and the next bill to read. Requests go through
PoliteClient: robots.txt, the rule 13 User-Agent, and one request a second per host. Every
payload is stored raw before it is parsed (rule 3).

With no `--session`, it reads the current regular session and, after 2025, the 83rd too, so the
history back to January 2025 is covered. Tests pass their own client and never reach NELIS.
"""

from __future__ import annotations

import sys
from collections import Counter
from datetime import UTC, date, datetime
from typing import Any

from kestrel_ingest.adapters.nv_nelis import endpoints
from kestrel_ingest.adapters.nv_nelis.fetch import overview_part
from kestrel_ingest.adapters.nv_nelis.live import session_slug
from kestrel_ingest.adapters.nv_nelis.parse import NV, SOURCE, TZ, parse_overview, parse_tree
from kestrel_ingest.fast.live import get_part, local_today
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawRef
from kestrel_ingest.pipeline.commit import _commit_hearing
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import (
    finish_run,
    load_cursor,
    save_cursor,
    start_run,
    store_raw,
)
from kestrel_ingest.snapshot import BillSnapshot

ADAPTER = f"{SOURCE}-hearings-backfill"
SINCE = date(2025, 1, 1)
CHUNK = 25  # bills between cursor saves


def _snap() -> BillSnapshot:
    return BillSnapshot(
        source=SOURCE,
        source_key="",
        jurisdiction_id=NV,
        session_identifier="",
        bill_type="",
        base_number=0,
        identifier="",
        origin_chamber_id=None,
        title="",
    )


def _slugs(today: date) -> list[str]:
    current = session_slug(today)
    out = [current]
    if endpoints.session_year(current) > 2025:
        out.append("83rd2025")
    return out


def _bill_id(cur: Any, session_identifier: str, bill_type: str, number: int) -> str | None:
    cur.execute(
        "select b.id::text from core.bills b join core.sessions s on s.id = b.session_id"
        " where s.jurisdiction_id = %s and s.identifier = %s and b.bill_type = %s"
        " and b.base_number = %s",
        (NV, session_identifier, bill_type, number),
    )
    row = cur.fetchone()
    return None if row is None else str(row[0])


def _session_id(cur: Any, session_identifier: str) -> str | None:
    cur.execute(
        "select id::text from core.sessions where jurisdiction_id = %s and identifier = %s",
        (NV, session_identifier),
    )
    row = cur.fetchone()
    return None if row is None else str(row[0])


def _bills_of(conn: Any, client: Any, store: Any, run_id: int, slug: str) -> list[list[Any]]:
    """Every bill in both houses' trees, stored raw (rule 3)."""
    out: list[list[Any]] = []
    for house, node in endpoints.TREE_NODES.items():
        part = get_part(client, f"tree-{house}", endpoints.tree(slug, node))
        store_raw(
            conn,
            store,
            run_id,
            RawObject(RawRef(SOURCE, f"{slug}/tree/{house}"), (part,)),
        )
        out.extend(
            [bill.key, bill.bill_type, bill.base_number, bill.identifier]
            for bill in parse_tree(part.body)
        )
    out.sort()
    return out


def run(
    conn: Any,
    client: Any,
    store: Any,
    *,
    now: datetime | None = None,
    slug: str | None = None,
    limit: int | None = None,
) -> RunResult:
    """One backfill start. `limit` stops after that many bills (a test or a short pass)."""
    now = now or datetime.now(UTC)
    today = local_today(now, TZ)
    run_id = start_run(conn, ADAPTER, NV, "backfill")
    counts: dict[str, int] = {"hearings": 0, "bills": 0, "unknown_bill": 0, "past": 0}
    errors: list[dict[str, str]] = []
    cur = conn.cursor()
    snap = _snap()
    value: dict[str, Any] = dict(load_cursor(conn, ADAPTER, NV).value)
    if not value.get("slugs") or (slug and slug not in value["slugs"]):
        value = {"slugs": [slug] if slug else _slugs(today)}
        value["slug_index"] = 0
        value["bills"] = []
        value["next"] = 0
    slugs = [str(s) for s in value["slugs"]]
    index = int(value.get("slug_index") or 0)
    bills: list[list[Any]] = [list(b) for b in value.get("bills") or []]
    next_bill = int(value.get("next") or 0)
    read = 0

    def save() -> None:
        value["slug_index"] = index
        value["bills"] = bills
        value["next"] = next_bill
        save_cursor(conn, ADAPTER, NV, Cursor(value))
        conn.commit()

    try:
        while index < len(slugs) and (limit is None or read < limit):
            current = slugs[index]
            session_identifier = endpoints.session_identifier(current)
            session_id = _session_id(cur, session_identifier)
            if not bills:
                bills = _bills_of(conn, client, store, run_id, current)
                next_bill = 0
                save()
            while next_bill < len(bills) and (limit is None or read < limit):
                key, bill_type, number, identifier = bills[next_bill]
                part = overview_part(client, current, int(key))
                ids = store_raw(
                    conn,
                    store,
                    run_id,
                    RawObject(RawRef(SOURCE, f"{current}/overview/{key}"), (part,)),
                )
                overview = parse_overview(part.body, current)
                bill_id = _bill_id(cur, session_identifier, str(bill_type), int(number))
                read += 1
                next_bill += 1
                counts["bills"] += 1
                for hearing in overview.hearings:
                    counts["hearings"] += 1
                    if hearing.starts_at.date() < SINCE:
                        counts["past"] += 1
                        continue
                    if bill_id is None:
                        counts["unknown_bill"] += 1
                        continue
                    _commit_hearing(
                        cur,
                        snap,
                        hearing,
                        bill_id,
                        session_id,
                        ids["overview"],
                        run_id,
                        "backfill",
                        TZ,
                        {"identifier": str(identifier), "source": SOURCE},
                    )
                conn.commit()
                if next_bill % CHUNK == 0:
                    save()
            if next_bill >= len(bills):
                index += 1
                bills = []
                next_bill = 0
            save()
            if errors:
                break
    except BaseException as e:
        conn.rollback()
        finish_run(conn, run_id, "failed", counts, [*errors, {"ref": "", "error": repr(e)}])
        raise
    status = "partial" if errors else "succeeded"
    finish_run(conn, run_id, status, counts, errors)
    return RunResult(run_id, status, Counter(counts), errors)


def main(argv: list[str]) -> int:
    args = list(argv)
    if "--session" in args:
        i = args.index("--session")
        slug = args[i + 1]
        del args[i : i + 2]
    else:
        slug = None
    if args:
        print(__doc__, file=sys.stderr)
        return 2
    from kestrel_ingest.db import connect
    from kestrel_ingest.fast.live import normalizer_url, raw_store
    from kestrel_ingest.http import PoliteClient, live_user_agent

    conn = connect(normalizer_url())
    try:
        result = run(conn, PoliteClient(live_user_agent()), raw_store(), slug=slug)
    finally:
        conn.close()
    print(f"run {result.run_id} {ADAPTER}: {result.status} {dict(result.counts)}")
    for error in result.errors[:50]:
        print(f"  {error['ref']}: {error['error']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
