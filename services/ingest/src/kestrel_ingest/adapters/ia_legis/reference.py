"""Reference rows an Iowa bill needs before it can be stored (K-131).

Iowa, its two chambers and the joint chamber the Open States reader files joint actions under
(`openstates.backfill.ensure_jurisdiction`), and one General Assembly's session as Open States
names it ('2025-2026'). Written with `on conflict do nothing`, so whichever source loads Iowa
first creates the rows and the other changes nothing. The session's dates come from Open States;
this adds none, so it never marks Iowa in session on its own.
"""

from __future__ import annotations

from typing import Any

from kestrel_ingest.adapters.ia_legis.parse import IA, JOINT
from kestrel_ingest.backfill.seed import ensure_state


def ensure_ia(conn: Any, session_identifier: str) -> None:
    ensure_state(conn, "ia")
    cur = conn.cursor()
    cur.execute(
        "insert into core.chambers (id, jurisdiction_id, kind, name, member_title)"
        " values (%s, %s, 'joint', 'Joint Session', 'Legislator') on conflict do nothing",
        (JOINT, IA),
    )
    cur.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering)"
        " values (%s, %s, %s, 'biennium', true) on conflict do nothing",
        (IA, session_identifier, session_identifier),
    )
    conn.commit()
