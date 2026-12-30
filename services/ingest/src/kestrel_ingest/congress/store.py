"""Import BILLSTATUS payloads into core (backfill only: no events, no deliveries).

Each bill is parsed into a `BillSnapshot` and written by the shared normalizer,
`kestrel_ingest.pipeline.commit.write_snapshot` (AGENTS.md rule 2, decision 0008), inside one
savepoint per bill. The committer skips a bill whose content_hash matches the stored one, so a
second run of the same payload writes nothing (rule 4), and it writes no events on a backfill
run (rule 5).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date
from typing import Any

from kestrel_ingest.backfill.rawstore import RawObject
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.backfill.seed import ensure_congress
from kestrel_ingest.congress.billstatus import committee_kind, parse_bill, read_zip
from kestrel_ingest.pipeline.commit import write_snapshot

__all__ = ["committee_kind", "import_billstatus", "importer"]

# Legislative dates for Congress are Eastern (AGENTS.md rule 7).
TIMEZONE = "America/New_York"


def _people(conn: Any) -> dict[str, str]:
    cur = conn.cursor()
    cur.execute("select bioguide_id, id from core.people where bioguide_id is not null")
    return {r[0]: str(r[1]) for r in cur.fetchall()}


def importer(today: date | None = None) -> Callable[[Any, Run, list[RawObject]], None]:
    def run_import(conn: Any, run: Run, raws: list[RawObject]) -> None:
        if not run.is_backfill:
            raise RuntimeError("the BILLSTATUS importer runs as a backfill only (no events)")
        day = today or date.today()
        people = _people(conn)
        sessions: set[str] = set()
        for raw in raws:
            congress = re.search(r"/BILLSTATUS/(\d+)/", raw.url)
            if congress:
                ensure_congress(conn, int(congress[1]))  # outside any item: a rollback keeps it
                sessions.add(congress[1])
            for name, xml in read_zip(raw.payload):
                with run.item(f"{raw.url} {name}"):
                    snap = parse_bill(xml, day, people)
                    if snap.session_identifier not in sessions:
                        ensure_congress(conn, int(snap.session_identifier))
                    result = write_snapshot(
                        conn,
                        snap,
                        run_id=run.id,
                        run_kind="backfill",
                        raw_object_id=raw.id,
                        timezone=TIMEZONE,
                    )
                    if not result.changed:
                        run.counts["bills_unchanged"] += 1
                    else:
                        run.counts["bills_inserted" if result.is_new else "bills_updated"] += 1
                        run.counts["sponsors_unmatched"] += sum(
                            1 for s in snap.sponsors if s.person_id is None
                        )
            if run.commit_every:
                conn.commit()

    return run_import


import_billstatus = importer()
