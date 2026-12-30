# 0143 Graded positions: the build

Date: 2026-11-26

## Context

Decision 0141 set the scale and rules for graded positions (K-88). It left the table's shape to the build, and the spec says nothing on several points the build has to settle: what a missing row means, what a client guest sees, how tags are stored, how the version review works, and where the shared rules live for the tasks not built yet (K-62, K-79, K-80, and the comment flow).

## Decision

1. **Table.** Positions live in `app.positions`, one row per bill and client in a workspace. The unique key is `(workspace_id, bill_id, client_id)` with nulls not distinct, so a bill on two lists (say a client's list and the firm's Budget list) has one position for each client, never two that can disagree. A null `client_id` is the workspace's own position. The row also holds:
   - `workspace_id`, with row-level security: read through `app.can_read(workspace_id, client_id)`, write through `app.can_edit`;
   - `grade` as `text` with a `CHECK` on the nine grades;
   - `reason`, plus `condition` and `draft_id`, which a second `CHECK` allows only on the two conditional grades;
   - `tags text[]`, `notes`, `bill_version_id`, `set_by`, and `set_at`.

   `watchlist_items.position` is deprecated, not dropped. The production migration runs before the web app and worker deploy (decision 0007), so the column and its check stay for one release: the previous web app can still read and write it, `amend` included, until the new one is live. No new code reads or writes it, and a later migration drops it (K-88b in `docs/TASKS.md`). A position the previous web app changes in that gap is not copied to `app.positions`. The ingest role may only read the table (AGENTS.md rule 2).
2. **Migration.** Each bill and client with an item gets one position, holding the item's old value, with `amend` mapped to `support_if_amended`. The setter and time come from the item's last `position.changed` audit row when one exists, otherwise from who added the item and when. When several lists for the same client (or several lists with no client) track one bill, the most recently set value wins (the later item id breaks a tie). Each other list whose value differs is named in the position's notes, for example "Before graded positions, other lists held: Budget, Oppose (set 2026-01-05)." so nothing is lost silently. The version is the bill's newest live version, so no migrated position starts flagged for review. `scripts/db/positions-migration-test.sh` checks the mapping on a scratch database. The copy turns off forced row-level security on `app.watchlist_items` and `app.audit_log` while it reads them and turns it back on after. `drizzle-kit migrate` runs every pending migration in one transaction (drizzle-orm's migrator), locally and in production (`scripts/db/migrate-production.sh`), so a failure part way rolls the toggles back with the rest.
3. **Missing row.** A tracked bill with no position for a client reads as monitor everywhere: views, alerts, reports, and dashboards.
4. **Whose position a view shows.**
   - The table, board, and activity feed show the position held for the item's list's client (the workspace's own for a list with no client). Every list tracking the bill shows the same one.
   - The bill page shows one block per holder: the client of each list tracking the bill, plus any client holding a position on it.
   - Dashboards and the alert text count each position once, under the client it is held for.
   - The editor chooses whom the position is for: the workspace or any current client, whether or not a list for that client tracks the bill. The bill must be on at least one list in the workspace. A position for a client from another workspace is refused.
   - A client report shows the position held for its client, and also takes a tracked bill the client holds a position on when no list of theirs tracks it.
5. **Client guests.** A guest sees only positions whose `client_id` is their client. They never see the workspace's own position or another client's. Row-level security enforces this in the web app. Ingest runs as a role that skips row-level security, so its alert query filters by the guest's client in code. A position's draft link reaches a viewer only when the draft is one they can list (`listDrafts`); otherwise the bill page sends no draft id. Which bills a guest sees is still set by their client's lists (spec section 6), not by positions.
6. **Text limits.** Reason is up to 280 characters, Condition and Notes up to 2,000, and the form shows the limits. A save over a limit is refused with a message for that field, and the form keeps what the user typed. The server never cuts text short.
7. **Removal.** A position belongs to the bill, not to a list. It stays while any list in the workspace, archived or not, still tracks the bill. When the last item on the bill in that workspace is removed (from a list or by untracking), every position on the bill in that workspace is deleted, each with a `position.removed` audit row holding its client and grade. Every lookup and delete runs through `inWorkspace`, scoped by `workspace_id`, so it never touches another workspace's rows.
8. **Tags** are free words entered comma separated: at most 12, each once (ignoring case), each up to 40 characters. Decision 0141 lets workspaces add tags without a managed tag list, so no list table is added now.
9. **Version review** is worked out when a page is read, and nothing is stored for it. A position is due for review when the bill has a live version whose `ordinal` is higher than that of the position's `bill_version_id`, or any live version at all when `bill_version_id` is null.
   - Saving a position stamps it with the newest version.
   - "Mark reviewed" moves the stamp to the newest version and writes `position.reviewed` to the audit log. The grade stays.
   - The flag shows as the words "Review position" on the table and the bill page.
10. **Audit.** Each save writes `position.changed`, targeting the position row, with the grade, reason, condition, draft, tags, and notes before and after. A save that changes nothing writes nothing.
11. **Shades in the dark theme.** "Darkest for strong" (decision 0141) means the shade that stands out most from the page. In the dark theme, where `--navy` itself turns lighter, the strong grades use the lightest navy and amber, and the conditional grades use the dimmest. Text keeps `--navy` and `--amber-ink`, so the contrast rules in decision 0081 still hold.
12. **Shared rules for work not built yet.** `packages/schema/src/positions.ts` holds:
    - the scale and its labels;
    - `isConflict`, the K-62 rule;
    - `parsePositionCommand` and `commandText`, the K-79 and K-80 grammar: `Position|Pos|Stance[:] <grade> [for <client>] [because <reason> | - <reason> | ; <reason>]`, with common wordings such as "strongly support" and "amend";
    - `commentStance`, the comment-flow preselect: support grades give support, oppose grades give oppose, neutral and concerns give Other, and monitor gives nothing.

    The Python side (`kestrel_ingest/positions.py`) keeps only the labels. Tests check both lists against the `CHECK` in `schema.sql`.

## Consequence

- **Waiting on other tasks:**
  - K-62 must call `isConflict` on positions held for different clients.
  - K-79 and K-80 must parse replies with `parsePositionCommand` and echo them with `commandText`.
  - The comment flow must preselect its stance with `commentStance`.
- A dashboard computed before this change may still hold `amend` until its next job run. Until then the dashboard shows such a value in its own column, labelled support if amended.
- A saved report query that filters on `amend` still matches support if amended.
