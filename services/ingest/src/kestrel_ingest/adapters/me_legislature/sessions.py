"""Maine's reference rows: the jurisdiction, its chambers, and each legislature as a session.

A legislature numbers its LDs for both of its years, so the numbering session is the
legislature ('133', the 133rd Legislature), like a Washington biennium. Its regular sessions
are dated child rows (kind 'regular', no bill numbering); a dated child is what tells the live
runner and the health check that Maine is in session (decision 0107).

The dates are the ones the Maine Constitution and 3 M.R.S. section 2 set, checked 2026-11-26:
the Legislature convenes on the first Wednesday of December after the election; its second
regular session convenes on the first Wednesday after the first Tuesday of January of the even
year; the statutory adjournment is the third Wednesday of June (first session) and of April
(second session). The Legislature may extend a session past that date; the adapter's decision
file says what follows.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from kestrel_ingest.adapters.me_legislature.parse import ME, ordinal
from kestrel_ingest.backfill.seed import ensure_state

# legislature -> (identifier, name, start, statutory adjournment) of each regular session
REGULAR_SESSIONS: dict[int, tuple[tuple[str, str, date, date], ...]] = {
    133: (
        ("133-1", "133rd Legislature, First Regular Session", date(2026, 12, 2), date(2027, 6, 16)),
        ("133-2", "133rd Legislature, Second Regular Session", date(2028, 1, 5), date(2028, 4, 19)),
    ),
}


def ensure_me(conn: Any, legislature: int) -> None:
    """Maine, its two chambers, and one legislature with its dated regular sessions. Rows
    another source wrote first stay as they are."""
    ensure_state(conn, "me")
    cur = conn.cursor()
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
        " values (%s, %s, %s, 'biennium', true) on conflict (jurisdiction_id, identifier)"
        " do nothing",
        (ME, str(legislature), f"{ordinal(legislature)} Legislature"),
    )
    for identifier, name, start, end in REGULAR_SESSIONS.get(legislature, ()):
        cur.execute(
            "insert into core.sessions (jurisdiction_id, parent_id, identifier, name, kind,"
            " bill_numbering, start_date, end_date)"
            " select %s, id, %s, %s, 'regular', false, %s, %s from core.sessions"
            " where jurisdiction_id = %s and identifier = %s"
            " on conflict (jurisdiction_id, identifier) do nothing",
            (ME, identifier, name, start, end, ME, str(legislature)),
        )
    conn.commit()
