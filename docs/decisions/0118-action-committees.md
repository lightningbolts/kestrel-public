# 0118 Actions linked to their committees (Washington, Open States)

## Context

"Most active committees" on a state dashboard counts `core.bill_actions` rows by `committee_id`. In production on 2026-11-24 that column was empty for every Washington and Open States action, so the panel was empty.

- WSLWS history lines carry no committee id. A committee's lines name it in text: a report or executive action starts with the committee's acronym ("SGOV - Majority; do pass."), a "Minority; ..." line is the second half of the report before it, and a referral ends with the committee's name ("First reading, referred to State Government & Tribal Relations.", "And refer to Ways & Means.").
- The Open States reader took a committee only when the action's own organization was a committee. In the dump an action's organization is almost always the chamber, and the committee is in `os.opencivicdata_billactionrelatedentity`, which the reader never read.

## Decision

- `ActionSnap` gains `committee_ref`, the committee as a Washington history line names it. It is left out of the snapshot's JSON when empty, so no other source's content hash changes.
- The WSLWS parser fills `committee_ref`: the acronym of a report line, that report's acronym for the "Minority;" lines after it (even past an "And refer to" line between them), and the name of a referral, with any note in parentheses dropped. Other lines get none.
- The committer matches a ref to one committee of the action's chamber, by acronym (`short_name`), by name, or by the name with the chamber in front, as hearings store it ("House Committee on Transportation", "House State Government & Tribal Relations"). Only a committee with seats or a hearing in the bill's session counts. A ref that fits two committees matches nobody, and so does "Rules 2 Review", which no committee is called. The keys are the ones the roster and hearing loaders use (`wa-wslws:committee:<Id>`).
- The Open States reader takes an action's committee from its organization when that is a committee, else from its related entities when exactly one is a committee organization. The committee is carried as a `CommitteeSnap` keyed by its Open States organization id, the key the committee loader uses. An action that names two committees gets none.
- Filling `committee_id` on a stored action is quiet, as sponsor links are in decision 0102: no event and no move of `changed_at`. Four passes do it:
  - On an unchanged fetch, the committer links stored actions with no committee whose ref now matches one.
  - After the Washington daily roster import, `link_wa` links stored Washington actions by their text.
  - At the end of every Open States live run, `relink_live_committees` links stored actions by the live `os` tables.
  - `python -m kestrel_ingest.pipeline.committees wa [il ca ...] [--dry-run]` does the same for rows stored before this change. `--dry-run` works for Washington and rolls back.
  - The Open States relink finds a stored action by its bill and action hash. The hash does not tell identical same-day actions apart, so it links them only when every source occurrence names the same one committee.
  - The CLI logs an Open States state's relink as an `openstates-committees` run, never an `openstates` one, and skips a state with no stored Open States bills. It writes no cursor. A finished `openstates` backfill run would make `is_baseline` treat the state's first live scrape as history and send no alerts for it.
- A committee already set on an action is never cleared by a later fetch that names none, or names one that no longer matches one to one, as a sponsor keeps its person. A fetch that names a different committee that matches replaces it.

## Consequence

- The new field changes the content hash once for every Washington bill, and for every Open States bill with an action that names a committee. The next fetch rewrites each one (`changed_at` moves once), and its committee writes are quiet.
- Production steps after the merge, run on the worker, never from a laptop:
  1. `python -m kestrel_ingest.pipeline.committees wa --dry-run`, then check the counts.
  2. `python -m kestrel_ingest.pipeline.committees wa`.
  3. `python -m kestrel_ingest.pipeline.committees il ca ...` with `OS_DATABASE_URL` set, or let each state's next live run link its actions.
  4. Re-run the dashboard job so "Most active committees" is recomputed.
- The Open States test uses the recorded Illinois rows, but that recording has no related-entity rows, so the test adds related-entity rows that point real actions at the recording's own committee organizations. `record_fixture.py` now records `opencivicdata_billactionrelatedentity`; the next recording should replace the added rows.
- A Washington ref two committees share, or a committee that left no seats or hearings in the session, stays unlinked.
