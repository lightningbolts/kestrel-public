"""Give stored special sessions kind 'special', quietly (K-96, decision 0116).

    python -m kestrel_ingest.openstates.session_kinds [--dry-run]

Open States leaves some special sessions unclassified (Georgia's 2026_ss) or files them as
primary (Minnesota's 2025s1), and the backfill stored them as 'regular' or 'biennium'. The
backfill never updates a stored session, so this sets `core.sessions.kind` to 'special' on every
stored session that `numbering.is_special` calls special by its name or identifier. It touches
no bill, records no events, and writes no deliveries (AGENTS.md rule 5). A second run changes
nothing. `--dry-run` prints what would change and rolls back.

Connects with KESTREL_NORMALIZER_DATABASE_URL, the one writer of core (rule 2). Production runs
it from the worker, never from a laptop.
"""

from __future__ import annotations

import os
import sys
from typing import Any

from kestrel_ingest.db import connect
from kestrel_ingest.openstates.numbering import is_special


def run(conn: Any, *, dry_run: bool = False) -> list[tuple[str, str, str]]:
    """Set kind 'special' where it is missing. Returns (abbr, identifier, old kind) per session."""
    cur = conn.cursor()
    cur.execute(
        "select s.id::text, j.abbr, s.identifier, s.name, s.kind from core.sessions s"
        " join core.jurisdictions j on j.id = s.jurisdiction_id"
        " where s.kind in ('regular', 'biennium') order by j.abbr, s.identifier"
    )
    fixed: list[tuple[str, str, str]] = []
    for session_id, abbr, identifier, name, kind in cur.fetchall():
        if not is_special("", identifier, name):
            continue
        conn.cursor().execute(
            "update core.sessions set kind = 'special' where id = %s and kind = %s",
            (session_id, kind),
        )
        fixed.append((abbr, identifier, kind))
    if dry_run:
        conn.rollback()
    else:
        conn.commit()
    return fixed


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if any(a != "--dry-run" for a in args):
        print("usage: session_kinds [--dry-run]", file=sys.stderr)
        return 2
    url = os.environ.get("KESTREL_NORMALIZER_DATABASE_URL")
    if not url:
        print("KESTREL_NORMALIZER_DATABASE_URL is not set (see .env.example)", file=sys.stderr)
        return 2
    conn = connect(url)
    try:
        fixed = run(conn, dry_run="--dry-run" in args)
    finally:
        conn.close()
    for abbr, identifier, kind in fixed:
        print(f"{abbr} {identifier}: {kind} -> special")
    print(f"{len(fixed)} session(s) {'would change' if '--dry-run' in args else 'changed'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
