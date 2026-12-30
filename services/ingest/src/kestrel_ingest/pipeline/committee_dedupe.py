"""Fold stored copies of one committee into its canonical row (K-422, decision 0480).

Before K-422 a fast adapter (Ohio's `oh-solar/cmte_...`) stored its own row for a committee
Open States had stored, and the Open States people repository's two files for one committee
(two `ocd-organization` ids) became two rows. This command finds, in each jurisdiction, the
active top-level committees of one chamber and name (`pipeline.committee_identity`), keeps the
canonical one, and for every other copy:

- moves its seats to the canonical row; a seat the canonical row already holds (the unique key
  committee, person, session, role) stays on the copy, which the next people import removes
  with the other seats its files no longer give;
- points every other reference at the canonical row: bill sponsors, bill actions, amendments,
  votes, hearings, and subcommittees (`parent_id`);
- sets the copy `active = false`. Its key stays, so the writer that owns it resolves to the
  canonical row by name on its next run instead of making a new row.

No row is deleted and no event is written (rule 26: this is not news). Run it twice and the
second run changes nothing.

    python -m kestrel_ingest.pipeline.committee_dedupe [--dry-run] [all | state ...]
"""

from __future__ import annotations

import os
import sys
from collections import Counter
from typing import Any

from kestrel_ingest.pipeline.commit import fold_committee_copies
from kestrel_ingest.pipeline.committee_identity import active_groups


def fold_jurisdiction(cur: Any, jurisdiction_id: str) -> Counter[str]:
    """Fold the jurisdiction's copies into their canonical rows. Returns counts of rows moved
    by table, and of committees retired. The writes are the committer's (rule 2)."""
    pairs = [
        (copy.committee_id, rows[0].committee_id)
        for rows in active_groups(cur, jurisdiction_id).values()
        for copy in rows[1:]
    ]
    return fold_committee_copies(cur, pairs)


def main(argv: list[str] | None = None) -> int:
    from kestrel_ingest.backfill.seed import BY_ABBR, STATES, US, jurisdiction_id
    from kestrel_ingest.db import connect

    args = sys.argv[1:] if argv is None else argv
    dry_run = "--dry-run" in args
    codes = [a.lower() for a in args if a != "--dry-run"]
    if codes in ([], ["all"]):
        codes = [s.abbr for s in STATES] + ["us"]
    unknown = [c for c in codes if c not in BY_ABBR and c != "us"]
    if unknown:
        print(
            f"usage: committee_dedupe [--dry-run] [all | state ...]; unknown: {unknown}",
            file=sys.stderr,
        )
        return 2
    url = os.environ.get("KESTREL_NORMALIZER_DATABASE_URL")
    if not url:
        print("KESTREL_NORMALIZER_DATABASE_URL is not set (see .env.example)", file=sys.stderr)
        return 2
    # A session-level timeout for the whole run, so this keeps the session pooler (decision 0340).
    conn = connect(url, session=True)
    try:
        conn.cursor().execute("set statement_timeout = '2min'")
        conn.commit()
        for code in codes:
            jur = US if code == "us" else jurisdiction_id(BY_ABBR[code])
            counts = fold_jurisdiction(conn.cursor(), jur)
            if dry_run:
                conn.rollback()
            else:
                conn.commit()
            print(code, dict(sorted(counts.items())), flush=True)
    finally:
        conn.rollback()
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
