# 0127 Folder views and toolbar

## Context

Design spec section 7 gives every workspace folder one toolbar (Mark all as seen, Share with up to
three member initials, Export, then the view switch and the chamber and sort menus) and four views:
Activity, Table, Board, and Timeline. All tracked bills had only Activity and Table, a list had
only Table and Board, and a client had only Table. No folder had the menus, Share, or Export, and no
Timeline existed (K-87 findings F-33 and N-15).

The spec does not say:

- where a Timeline phase starts and ends,
- what the chamber and sort menus offer,
- what Share and Export open from the toolbar,
- or which view each folder opens on.

## Decision

1. **Same four views everywhere.** All tracked bills, a list, and a client share one toolbar
   (`components/FolderToolbar.tsx`) and one view body (`components/FolderBody.tsx`). All tracked
   bills opens on Activity, as before. A list and a client open on Table, as before. The view,
   chamber, and sort are query values, so a link or a reload keeps them.
2. **Timeline phases come from classified actions, not stage events.** A backfill writes no
   events (AGENTS.md rule 5), so stage events would leave history blank. `lib/data/timeline.ts`
   reads `core.bill_actions` classifications in the origin chamber: committee runs from the first
   `referral-committee` to the first `committee-passage*` (or origin passage when no report is
   recorded), and floor runs from that report to origin `passage`. Second chamber runs from the
   first action in the other chamber on or after origin passage to `passage` there. An open phase
   runs to today in the legislature's own zone while the bill is live. Once the bill has passed
   both chambers or ended, it runs to the last action instead.
3. **Marks.** A hearing is one diamond on its date in the legislature's zone (rule 7). Cancelled
   or removed hearings are left out. A recorded vote is any vote on the bill except `unrecorded`.
   Cutoffs are the `core.session_cutoffs` rows for the bills' session and its child sessions.
4. **Fewer than 20 bills shows a table** (AGENTS.md section 8): one row per bill with the phase
   dates, hearing dates, and vote dates, then the cutoff list. From 20 bills up, the view draws
   the Gantt in `--s2` to `--s4`, with month labels, a text title on every mark, and a legend.
   Both forms list the cutoffs in words under the view.
5. **Menus.** The chamber menu has one entry per chamber kind among the folder's bills, named by
   the chambers' own names, plus "All chambers". It hides when the folder has only one kind. Sort
   offers Latest action (the existing default), Bill number, and Furthest stage. Activity is
   newest first by definition, so it has no sort menu, but the chamber menu filters it in SQL.
6. **Share and Export.** Share opens the Members settings page, which holds the share dialog's
   content, and shows the first three members (owners first) as initials. A client guest sees
   neither button. Export opens Reports, where an editor saves a CSV, PDF, or Word report of the
   folder. Files are made on the worker server (rule 24). Viewers do not see Export, because only
   editors can save a report.

## Consequence

- Every folder now has all four views and the menus, with no new table or route.
- The fiscal roll-up on the dashboard still waits for fiscal notes (K-24, then K-66). No fiscal
  note load runs in `infra/cron/crontab` yet.
- If a source sends no classifications, its bills show "Not yet" for phases but still show
  hearings, votes, and cutoffs. Fixing that belongs in the normalizer, not the view.
