"""Count the D.C. Council's stored final readings as passage, in place (K-346, decision 0417).

    python -m kestrel_ingest.maintenance dc-final-reading [--dry-run]

The Open States reader now adds `passage` to a D.C. action whose description starts with
"Final Reading", and gives a D.C. vote on such a motion the motion kind `passage`
(`source.final_reading`). This command applies the same rule to the D.C. actions and votes
already in core, so the stored history agrees with what the next load would write:

* a stored D.C. "Final Reading" action gets `passage` added to its classifications;
* a stored D.C. "Final Reading" vote of kind `other` becomes `passage` (a committee, amendment,
  or override vote keeps its kind, as `_motion_kind` would give it);
* each bill with a touched action gets the stage the stage machine walks to from its stored
  actions (`stage.final_stage`, one house), the way the normalizer computes it.

It writes no core.bill_events row and no delivery (AGENTS.md rule 5): these are stored facts,
not news. `action_hash` is unchanged (rule 8 keeps classification out of it), and so are
`content_hash` and `changed_at` (rule 4). A pass that changed anything logs a `backfill` run
(adapter `openstates`, jurisdiction D.C.) after its commit, so the hourly dashboard job recounts
D.C. (decision 0146). `--dry-run` prints the counts and rolls back. A second run changes nothing.

Connects with KESTREL_NORMALIZER_DATABASE_URL, the one writer of core (rule 2). Production runs
it from the worker, never from a laptop.
"""

from __future__ import annotations

from typing import Any

from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS
from kestrel_ingest.pipeline.commit import add_stored_passage
from kestrel_ingest.pipeline.runs import finish_run, start_run

DC = JURISDICTIONS["dc"]
# The SQL form of source.final_reading's pattern: the text starts with "final reading".
FINAL_READING_SQL = r"^\s*final reading\M"


def run(conn: Any, *, dry_run: bool = False) -> dict[str, int]:
    """Apply the final reading rule to D.C.'s stored actions and votes. Returns the counts.
    The writes are the committer's (`commit.add_stored_passage`, decision 0008)."""
    counts = add_stored_passage(conn.cursor(), DC.id, FINAL_READING_SQL, unicameral=DC.unicameral)
    if dry_run:
        conn.rollback()
        return counts
    conn.commit()
    if any(counts.values()):
        run_id = start_run(conn, "openstates", DC.id, "backfill")
        finish_run(conn, run_id, "succeeded", counts, [])
    return counts
