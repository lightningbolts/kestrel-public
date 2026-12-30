# 0417 Count the D.C. Council's final reading as passage

## Context

The D.C. Council passes a bill at its final reading. The Open States D.C. scraper tags each
"Final Reading" action only `reading-3`, and its "Final Reading" votes carry no `passage`
class. Our Open States reader passed the classes through, so no stored D.C. action was
`passage` and `_motion_kind` made every final reading vote `other`. In production (read-only,
2026-12-01) Council Period 26 had 1,938 bills, 3,057 "Final Reading" actions, and 1,245
"Final Reading" votes, every one with result `pass`. No D.C. bill reached a `passed_*` stage
(628 sat at `in_committee` after their final reading), and the district map's passed-bill
measures (`median_days`, decision 0270) showed "No bill sponsored by a current member has
passed its first chamber" for every D.C. ward (K-346).

## Decision

1. **The reader.** For D.C. only (`district:dc`), an action whose description starts with
   "Final Reading" (case-insensitive, after leading spaces) gets `passage` added after the
   source's classes (`source.action_classes`), and a vote whose motion starts with "Final
   Reading" is classed as if `passage` were among its motion classes. `_motion_kind`'s order is
   kept: a committee, amendment, or override vote at the final reading keeps that kind. Other
   readings ("First Reading", "Notice of Final Reading") and other legislatures, Maryland's
   "Third Reading Passed" among them, are unchanged. `action_hash` is unchanged: rule 8 keeps
   classification out of it.
2. **The stored history.** `python -m kestrel_ingest.maintenance dc-final-reading
   [--dry-run]` (`openstates.dc_final_reading`, its writes in `pipeline.commit.add_stored_passage`
   because the committer is the one writer of bill tables, decision 0008) applies the same rule in place to the D.C.
   actions and votes already in core: `passage` is added to a "Final Reading" action that lacks
   it, a "Final Reading" vote of kind `other` becomes `passage`, and each bill with a touched
   action gets the stage `stage.final_stage` walks to from its stored live actions (one house:
   `passed_both`), as the normalizer computes it for an Open States snapshot. It writes no
   `core.bill_events` row and no delivery (rule 5), and leaves `content_hash` and `changed_at`
   alone (rule 4), as the restage pass does (decision 0108). A pass that changed anything logs a
   `backfill` run (adapter `openstates`, jurisdiction D.C.) after its commit, so the dashboard
   job recounts D.C. (decision 0146). A second pass changes nothing and logs no run. It connects
   with `KESTREL_NORMALIZER_DATABASE_URL`, the one writer of core (rule 2). It is a subcommand
   of the existing maintenance entry point; `python -m kestrel_ingest.maintenance` with no
   arguments still runs the partition maintenance.

## Consequence

- Without the command, the next D.C. load would make the same change: the classes differ, so
  the bill's hash changes, but its actions are not new, so the committer writes no
  `stage.changed` event for them. The command does it now, without a load.
- After the command, D.C.'s stored content hashes no longer match what the reader writes, so
  the next Open States D.C. load rewrites each of those bills once (no events, `changed_at`
  moves). That is a one-time cost of about 1,900 bills.
- The district map's passed-bill measures and the dashboard's pass counts include D.C. bills
  after the next recount.
