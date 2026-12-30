"""Write a parsed Massachusetts hearing through the shared committer (K-545).

The bill runner and the hearings backfill both use this. It resolves the hearing's agenda bills
by identity (rule 6) and calls the committer's own hearing writer, so a hearing has one stored
row and one agenda item per bill.

A live run records the hearing's events through core.record_event() (rule 26), as every other
adapter's hearings do; the past-hearings backfill passes "backfill" and writes none (rule 5).
"""

from __future__ import annotations

from typing import Any

from kestrel_ingest.adapters.ma_malegislature.bills import MA, SOURCE, split_key
from kestrel_ingest.adapters.ma_malegislature.parse import TZ
from kestrel_ingest.pipeline.commit import _commit_hearing, record_events
from kestrel_ingest.pipeline.runs import RunKind
from kestrel_ingest.snapshot import BillSnapshot, HearingSnap

SNAP = BillSnapshot(
    source=SOURCE,
    source_key="",
    jurisdiction_id=MA,
    session_identifier="",
    bill_type="",
    base_number=0,
    identifier="",
    origin_chamber_id=None,
    title="",
)


def bill_id(cur: Any, session_identifier: str, key: str) -> str | None:
    """core.bills id of a Massachusetts bill by its court and key, or None."""
    parts = split_key(key)
    if parts is None:
        return None
    cur.execute(
        "select b.id::text from core.bills b join core.sessions s on s.id = b.session_id"
        " where s.jurisdiction_id = %s and s.identifier = %s and b.bill_type = %s"
        " and b.base_number = %s",
        (MA, session_identifier, parts[0], parts[1]),
    )
    row = cur.fetchone()
    return None if row is None else str(row[0])


def session_id(cur: Any, session_identifier: str) -> str | None:
    cur.execute(
        "select id::text from core.sessions where jurisdiction_id = %s and identifier = %s",
        (MA, session_identifier),
    )
    row = cur.fetchone()
    return None if row is None else str(row[0])


def write(
    cur: Any,
    hearing: HearingSnap,
    bill: str,
    session: str | None,
    raw_object_id: int | None,
    run_id: int,
    identifier: str,
    run_kind: RunKind = "backfill",
) -> int:
    """Write the hearing and this bill's item on it; a live run records its events. Returns the
    events recorded. The caller commits."""
    events = _commit_hearing(
        cur,
        SNAP,
        hearing,
        bill,
        session,
        raw_object_id,
        run_id,
        run_kind,
        TZ,
        {"identifier": identifier, "source": SOURCE},
    )
    return record_events(cur, bill, events, run_id) if run_kind == "live" else 0
