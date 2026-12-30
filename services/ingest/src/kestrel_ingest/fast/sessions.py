"""Sessions an adapter finds on its own source (K-250, decision 0325).

An adapter learns of a new session from the source's own session list or folders, and creates
the session's `core.sessions` row once the source lists at least one bill for it, not on a
fixed calendar date and not when Open States adds it. A legislature that takes prefiled bills
weeks before it convenes (Texas from the Monday after the election) is followed from its first
prefiled bill.

* `ensure_session` writes the row (`on conflict do nothing`: an Open States row of the same
  identifier, or one made earlier, is kept as it is) and says whether it is new.
* `due_probe` keeps a source from being asked about a session that has no bills yet more than
  once an hour: an adapter keeps `{code: ISO time}` of its empty probes in its cursor.

The first read of a new session is quiet (rule 5): each adapter backfills a session its cursor
has not seen. A new session is its own `core.sessions` row, so HB 1 of 2027 is a different bill
from HB 1 of 2025 (rule 6).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

PROBE_EVERY = timedelta(hours=1)  # an empty session is asked about again no sooner than this


def ensure_session(
    conn: Any,
    jurisdiction_id: str,
    identifier: str,
    name: str,
    kind: str,
    start: date | None,
    end: date | None,
) -> bool:
    """The session's row, a numbering session. True when this call created it."""
    cur = conn.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, %s, %s, %s, true, %s, %s)"
        " on conflict (jurisdiction_id, identifier) do nothing returning id",
        (jurisdiction_id, identifier, name, kind, start, end),
    )
    made = cur.fetchone() is not None
    conn.commit()
    return made


def has_session(conn: Any, jurisdiction_id: str, identifier: str) -> bool:
    cur = conn.cursor()
    cur.execute(
        "select exists (select 1 from core.sessions where jurisdiction_id = %s"
        " and identifier = %s)",
        (jurisdiction_id, identifier),
    )
    found = bool(cur.fetchone()[0])
    conn.commit()
    return found


def due_probe(probed: dict[str, str], code: str, now: datetime) -> bool:
    """Whether a session with no bills at its last probe may be asked about again."""
    last = probed.get(code)
    return last is None or now - datetime.fromisoformat(last) >= PROBE_EVERY
