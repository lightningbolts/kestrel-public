"""Link stored actions and committee votes to their committees (K-227, decision 0308).

    python -m kestrel_ingest.pipeline.committee_links [--dry-run] [all | <state> ... | us]

New rows are linked as they are written (`commit.snapshot_action_committees`,
`vote_committees.link_vote_committees`, hearings by committee name), and the committees
import relinks a state after it seats members. The catch-up works in two passes.
In each jurisdiction, each stored action with no committee gets the committee its text names
(or, for a report, the committee of the bill's last referral in that chamber), then each
committee vote with a missing or unresolved body is retried from its source fields
(decision 0771). `BATCH` bills a statement, each committed; no events and no move of
`changed_at` (rule 5). `--dry-run` counts and rolls back. No cron line: it is not needed again.

Connects with KESTREL_NORMALIZER_DATABASE_URL, the one writer of core (AGENTS.md rule 2).
Production runs it from the worker, never from a laptop.
"""

from __future__ import annotations

import os
import sys
from collections import Counter
from itertools import groupby
from typing import Any

from kestrel_ingest.pipeline.committee_refs import action_committees, load_committees
from kestrel_ingest.pipeline.vote_committees import (
    NEEDS_LINK,
    link_vote_committees,
    unlink_floor_votes,
)

BATCH = 500  # bills a statement and commit

_BILLS = """
select b.id::text, b.session_id::text from core.bills b
 where b.jurisdiction_id = %s
   and exists (select 1 from core.bill_actions a where a.bill_id = b.id
                and a.committee_id is null and a.removed_at is null
                and a.classification && array['referral-committee', 'committee-passage',
                    'committee-passage-favorable', 'committee-passage-unfavorable',
                    'committee-failure'])
   {scope}
 order by b.session_id, b.id
"""

_ACTIONS = """
select a.bill_id::text, a.id::text, a.chamber_id, a.description, a.classification,
       a.committee_id::text
  from core.bill_actions a
 where a.bill_id = any(%s::uuid[]) and a.removed_at is null
 order by a.bill_id, a.acted_on, a.ordinal
"""

_VOTES = f"""
select v.id::text from core.votes v join core.chambers c on c.id = v.chamber_id
 where c.jurisdiction_id = %s and {NEEDS_LINK}
   {{scope}}
 order by v.session_id, v.chamber_id, v.id
"""


def link_bills(cur: Any, jurisdiction_id: str, session_id: str, bill_ids: list[str]) -> int:
    """Link the stored actions of these bills (one session) that have no committee. Returns
    the actions set."""
    committees = load_committees(cur, jurisdiction_id, session_id)
    if not committees:
        return 0
    cur.execute(_ACTIONS, (bill_ids,))
    pairs: list[tuple[str, str]] = []
    for _bill, group in groupby(cur.fetchall(), key=lambda r: r[0]):
        rows = list(group)
        found = action_committees([(r[2], r[3], r[4] or [], r[5]) for r in rows], committees)
        pairs.extend((r[1], c) for r, c in zip(rows, found, strict=True) if c and r[5] is None)
    from kestrel_ingest.pipeline.commit import set_stored_action_committees

    return set_stored_action_committees(cur, pairs)


def relink_jurisdiction(
    conn: Any,
    jurisdiction_id: str,
    *,
    commit: bool = False,
    dry_run: bool = False,
    sessions: list[str] | None = None,
) -> dict[str, int]:
    """Link one jurisdiction's stored actions and committee votes with no committee, `BATCH`
    bills or votes a statement. With `commit` each batch commits; with `dry_run` each rolls
    back. `sessions` limits both reads to those sessions (the committees import passes the
    sessions it seated, K-311, decision 0384); None reads every session. Writes no events."""
    if sessions is not None and not sessions:
        return {}
    counts: Counter[str] = Counter()
    params: tuple[Any, ...] = (jurisdiction_id,)
    bill_scope = vote_scope = ""
    if sessions is not None:
        params = (jurisdiction_id, list(sessions))
        bill_scope = "and b.session_id = any(%s::uuid[])"
        vote_scope = "and v.session_id = any(%s::uuid[])"

    def done() -> None:
        if dry_run:
            conn.rollback()
        elif commit:
            conn.commit()

    cur = conn.cursor()
    cur.execute(_BILLS.format(scope=bill_scope), params)
    bills = cur.fetchall()
    for session_id, group in groupby(bills, key=lambda r: r[1]):
        ids = [r[0] for r in group]
        for i in range(0, len(ids), BATCH):
            counts["action_committees_linked"] += link_bills(
                conn.cursor(), jurisdiction_id, session_id, ids[i : i + BATCH]
            )
            done()
    counts["floor_votes_unlinked"] += unlink_floor_votes(
        conn.cursor(), jurisdiction_id, vote_scope, params[1:]
    )
    done()
    cur = conn.cursor()
    cur.execute(_VOTES.format(scope=vote_scope), params)
    votes = [r[0] for r in cur.fetchall()]
    for i in range(0, len(votes), BATCH):
        counts["vote_committees_linked"] += link_vote_committees(
            conn.cursor(), votes[i : i + BATCH]
        )
        done()
    return {k: v for k, v in counts.items() if v}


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
            f"usage: committee_links [--dry-run] [all | state ...]; unknown: {unknown}",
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
            print(code, relink_jurisdiction(conn, jur, commit=True, dry_run=dry_run), flush=True)
    finally:
        conn.rollback()
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
