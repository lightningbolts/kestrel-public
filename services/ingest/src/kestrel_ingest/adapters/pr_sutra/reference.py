"""Puerto Rico's reference rows: the jurisdiction, its two chambers, and the cuatrienio.

Written with `on conflict do nothing`, so the Open States backfill and this adapter make the same
rows whichever runs first. Puerto Rico numbers its measures per cuatrienio, the four-year term
of the Legislative Assembly, and Open States names the session the same way ('2025-2028'), so a
SUTRA measure and its Open States copy are one bill (rule 6).
"""

from __future__ import annotations

from datetime import date
from typing import Any

from kestrel_ingest.adapters.pr_sutra.parse import PR
from kestrel_ingest.backfill.seed import ensure_state

# The dated cuatrienios. The 2025-2028 Assembly first met on January 13, 2025 (the second Monday
# of January after the election, Constitution of Puerto Rico, Art. III, sec. 10); its term runs
# through 2028. These are the dates Open States gives the same session, so either source makes
# the same row. A dated session covering today is what makes the runner poll every 5 minutes
# (`fast.in_session`). A cuatrienio not listed here is stored with no dates.
CUATRIENIOS: dict[str, tuple[date, date]] = {
    "2025-2028": (date(2025, 1, 13), date(2028, 12, 31)),
}


def ensure_session(conn: Any, cuatrienio: str) -> None:
    start, end = CUATRIENIOS.get(cuatrienio, (None, None))
    conn.cursor().execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values (%s, %s, %s, 'biennium', true, %s, %s)"
        " on conflict (jurisdiction_id, identifier) do nothing",
        (PR, cuatrienio, f"{cuatrienio} Session", start, end),
    )


def ensure_pr(conn: Any) -> None:
    ensure_state(conn, "pr")
    for cuatrienio in CUATRIENIOS:
        ensure_session(conn, cuatrienio)
    conn.commit()
