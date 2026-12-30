"""Link stored actions to their committees, in place (decision 0118).

    python -m kestrel_ingest.pipeline.committees wa [il ca ...] [--dry-run]

Washington: WSLWS history lines carry no committee id, so each stored action with no committee
gets the committee its text names (an acronym, 'TR - Majority; do pass.', or a referral's
name, 'referred to Transportation.'), when exactly one committee of the action's chamber fits,
one that sat in the bill's session first (`commit.link_action_committees`, decision 0308).

An Open States state: each stored action with no committee gets the committee the live `os`
tables name for it (`openstates.live.relink_live_committees`). That needs OS_DATABASE_URL.

Either way it writes no events and leaves `changed_at` alone. New writes are matched by the
committer as they arrive, and every Washington roster import and Open States live run repeats
this; the command is for the rows stored before decision 0118. `--dry-run` counts and rolls
back.

Connects with KESTREL_NORMALIZER_DATABASE_URL, the one writer of core (AGENTS.md rule 2). Each
state commits on its own. Production runs it from the worker, never from a laptop.
"""

from __future__ import annotations

import os
import sys
from itertools import groupby
from typing import Any

from kestrel_ingest.adapters.wa_wslws.history import stored_refs
from kestrel_ingest.db import connect
from kestrel_ingest.identity import WA
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS
from kestrel_ingest.openstates.live import relink_live_committees
from kestrel_ingest.pipeline.commit import link_action_committees
from kestrel_ingest.pipeline.runs import finish_run, start_run

BATCH = 5000


def wa_refs(cur: Any) -> list[tuple[Any, str | None, str | None, Any]]:
    """(action id, chamber, ref, session id) for Washington's stored actions that have no
    committee and whose text names one."""
    cur.execute(
        "select a.bill_id, a.id, a.chamber_id, a.actor, a.description,"
        " a.committee_id is null, b.session_id"
        " from core.bill_actions a join core.bills b on b.id = a.bill_id"
        " where b.jurisdiction_id = %s and a.removed_at is null"
        " order by a.bill_id, a.acted_on, a.ordinal",
        (WA,),
    )
    out: list[tuple[Any, str | None, str | None, Any]] = []
    for _bill, group in groupby(cur.fetchall(), key=lambda r: r[0]):
        rows = list(group)
        refs = stored_refs([(r[1], r[2], r[3], r[4]) for r in rows])
        out.extend(
            (r[1], r[2], ref, r[6]) for r, ref in zip(rows, refs, strict=True) if ref and r[5]
        )
    return out


def link_wa(cur: Any) -> dict[str, int]:
    refs = wa_refs(cur)
    linked = 0
    for i in range(0, len(refs), BATCH):
        linked += link_action_committees(cur, refs[i : i + BATCH])
    return {"named": len(refs), "linked": linked}


# The run this CLI logs for an Open States state. Not 'openstates': a finished 'openstates'
# backfill run tells `is_baseline` that the state's history is loaded, and a relink loads none.
RELINK_ADAPTER = "openstates-committees"


def link_openstates(source: Any, conn: Any, state: str) -> dict[str, int]:
    """One Open States state, in a run of its own logged as a backfill (it records no events,
    rule 5), so the committees it upserts name a run. A state with no stored Open States
    bills is skipped with no run. It never writes an Open States cursor or run."""
    j = JURISDICTIONS[state]
    cur = conn.cursor()
    cur.execute(
        "select exists (select 1 from core.bill_source_ids s join core.bills b on b.id = s.bill_id"
        " where s.source = 'openstates' and b.jurisdiction_id = %s)",
        (j.id,),
    )
    (stored,) = cur.fetchone()
    conn.commit()
    if not stored:
        return {"linked": 0}
    run_id = start_run(conn, RELINK_ADAPTER, j.id, "backfill")
    conn.commit()
    status, linked = "failed", 0
    try:
        linked = relink_live_committees(source, conn, j, run_id)
        status = "succeeded"
    finally:
        conn.rollback()
        finish_run(conn, run_id, status, {"action_committees_relinked": linked}, [])
        conn.commit()
    return {"linked": linked}


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    dry_run = "--dry-run" in args
    states = [s.lower() for s in args if s != "--dry-run"]
    unknown = [s for s in states if s not in JURISDICTIONS]
    if not states or unknown:
        print(f"usage: committees <state> ... [--dry-run]; unknown: {unknown}", file=sys.stderr)
        return 2
    others = [s for s in states if s != "wa"]
    if dry_run and others:
        print("--dry-run is for wa only: an Open States relink commits as it goes", file=sys.stderr)
        return 2
    url = os.environ.get("KESTREL_NORMALIZER_DATABASE_URL")
    if not url:
        print("KESTREL_NORMALIZER_DATABASE_URL is not set (see .env.example)", file=sys.stderr)
        return 2
    os_url = os.environ.get("OS_DATABASE_URL")
    if others and not os_url:
        print("OS_DATABASE_URL is not set: an Open States state reads os", file=sys.stderr)
        return 2
    conn = connect(url)
    source = connect(os_url) if others and os_url else None
    try:
        for state in states:
            if state == "wa":
                counts = link_wa(conn.cursor())
                if dry_run:
                    conn.rollback()
                else:
                    conn.commit()
            else:
                counts = link_openstates(source, conn, state)
            print(state, "(dry run, rolled back)" if dry_run else "", counts)
    finally:
        conn.close()
        if source is not None:
            source.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
