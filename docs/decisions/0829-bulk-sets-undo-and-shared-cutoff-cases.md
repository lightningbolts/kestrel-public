# 0829 Bulk edits as sets, Undo for list removals, and one set of cutoff cases

## Context

K-929 has three parts.

- **Bulk edits.** Assign owner, Set position, Add to list, Remove, and Mark seen ran one query per bill while holding row locks, so a selection of 100 bills held its locks for 100 round trips.
- **Undo.** A removal (one bill or a selection) could not be taken back. Positions go with the last item of a bill (decision 0143), so putting the items back is not enough.
- **Cutoff rules.** They exist in Python (`insights/cutoffs.py`, `compute.py`) and TypeScript (`lib/data/triage.ts`), and decision 0818 only says that a change to one must change both.

`app.audit_log` is append-only (rule 19), and its read policy lets only owners and admins read it, so an editor cannot read their own removal back.

## Decision

1. **Bulk edits run a fixed number of statements** whatever the selection size. Audit rows go in with one insert (`lib/data/auditBatch.ts`), in the order the per-bill loop wrote them, with the same `before` and `after`. Lock order, conflict rules, the confirm count of a removal that deletes positions, the Free plan limit under its lock, `workspace_id` filters, return counts, and refusal messages are unchanged. No trigger on an `app` table reads a row at a time (checked against `schema.sql`).
2. **A list removal records what undo needs, and Undo restores from that and nothing else.**
   - Each `item.removed` row also holds the item's client, owner, priority, added date, and who added it. Each `position.removed` row holds the whole position. Both carry a token the server made for the removal (`before.undo`).
   - The toast offers Undo and sends only the token and the workspace. `restoreRemoval` (`lib/data/undo.ts`) restores for the same user, in the same workspace, within 10 minutes, while that user can still edit, onto an open list, and once only. A `removal.undone` row marks the token used, and a lock on the token makes two undos at once restore once.
   - It restores the items with their original ids. It skips an item the bill gained again since, and a position someone set since, and it keeps the owner only while that person is still a member who can edit (decision 0817). The Free plan's bill limit applies as it does to adding a bill. Undo writes `item.restored`, `position.restored`, and `removal.undone` rows.
   - **One migration**, `0037_audit_undo_read`: a `SELECT` policy on `app.audit_log` lets a user who can edit read the removal and undo rows they themselves wrote in the last 15 minutes. Owners and admins already read the whole log. Nobody gains update or delete. The code, not the policy, enforces the 10 minutes.
3. **The cutoff rules share one fixture**, `packages/schema/fixtures/cutoff_cases.json`, run by `services/ingest/tests/test_k929_cutoff_cases.py` and `apps/web/test/k929-cutoff-cases.test.ts`. Its expected values come from decision 0315's table and decision 0818, not from either implementation. It covers every branch of `applies`, `cleared`, and `bound`, the near (0 to 3 days) and missed split, carryover and out-of-session bills, exempt bills, and days left across time zones and daylight-saving edges. When the two sides disagree on a case, the spec decides which is wrong.

## Consequence

- A bulk edit holds its locks for a fixed number of round trips.
- A removal's toast reads "Removed 3 bills from the list." (or "Removed 1 bill from the list.") with an Undo button; without scripts there is no button and the words are the same. The old words ("Bill removed from the list", "3 bills removed from the list") are gone.
- Undo works for 10 minutes. After that, and for anyone but the person who removed, it says there is nothing to undo or that the time passed.
- At the time of writing, the two cutoff implementations agree on every case in the fixture.
- The `days` cases run the production SQL itself, in Postgres, at each case's fixed instant, zone, and date: `CUTOFF_TODAY_SQL` and `CUTOFF_DAYS_LEFT_SQL` are exported from `triage.ts` and `insights/compute.py`, and the cutoffs queries are built from them. A change to either (UTC, say) fails both suites.
- Undo keeps its list open and takes locks in the order bulk copy does. It reads the lists it restores onto `FOR SHARE` until commit, so an archive waits for it. It then locks the bill's items, then takes the Free plan's limit lock, then writes. A client deleted since comes back as no client; the restore never fails on that key.
- A removal whose items another editor already removed deletes nothing and returns 0 ("already off the list"), even when it carried a position count to confirm.
