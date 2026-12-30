# 0401 Old bill links follow a carried-over bill to its two-year term

## Context

Decision 0389 (K-316) stores each carried-over bill in Oklahoma, Hawaii, New Hampshire and
Virginia once, under the state's two-year term (`2025-2026`; Virginia `2026-2027`), with each
year a child session of the term. Hawaii's resolutions stay in their year. Its section 6 lists
what that breaks on the web, and its section 7 asks for a one-off web script that moves app rows
off a group the merge leaves in place. K-328 does both before PR 419 merges.

## Decision

### 1. Redirect

When a bill address matches no bill, `billTermByKey` (`lib/data/public.ts`) asks whether the
session it names is a child of a term that holds a bill of that type and number. If so, the bill
page, the text page, and the weigh-in card redirect permanently (308, `permanentRedirect`) to the
same page under the term, with the query string kept. A bill no session holds stays a 404.

Votes, workspace bill pages and the sitemap need nothing: votes and workspace bills are addressed
by id, the sitemap lists no bills (decision 0038), and every bill link the app builds reads the
bill's session from the database. The bot already reads a year as any session that spans it.

### 2. Current session

`currentSession` is unchanged: it picks the newest top-level session, now the term.
`currentSessionForBill` returns the bill's own session when it is a child of that session, so
the bill page's past-session banner and the comment-form check treat a Hawaii resolution of 2026
as current. The subject menu of `/bills` counts the current session's bills and its children's.

### 3. Session filter

The filter menus carry `sessionFamilies`: for each session, its parent and children that hold
bills. A filter on a term lists the term's bills and its years' resolutions; a filter on a year
lists the year's own bills and the term's, so a saved `/bills?state=ok&session=2026` still lists
the bills that moved. A year whose bills all moved has no bills of its own, so it is accepted as
a filter through `sessionFamilies` though the menu does not offer it. Only relatives with bills
count, so a Washington biennium, whose child sessions hold none, keeps the one-session query that
reads the per-session index in order (decision 0059).

### 4. App rows on left groups

Rule 2 lets only the web app write `app`, and every `app` table that holds workspace rows forces
row-level security, so the web role sees nothing without a member's id. So:

- **`app.carryover_app_rows(kept, other)`** (Drizzle 0025), `security definer`, executable only by
  `kestrel_web`, lists every app row that names the other copy (list entries, positions, notes,
  lobbying entries, views, text notes, and drafts on its versions). Like `app.bot_senders`, it
  reads each workspace as each of its members in turn, so it sees only what members see. It
  names the member each move runs as: the workspace's first owner, admin or editor for shared
  rows; the author for a note or a text note, while they can edit; the user for a view, while a
  member. It refuses two bills that are not copies of one bill (same legislature, type and number,
  in a term and its year or two years of one term), so it cannot read or move anything else.
- **`apps/web/scripts/move-carryover-app-rows.ts --pair <kept>,<other> [--dry-run]`** runs as
  `kestrel_web` and, per pair in one transaction, moves each row as its member under the usual
  policies and writes one `app.audit_log` row per move (`bill.carryover_moved` or
  `bill.carryover_merged`, the member as the actor). A list entry already on the kept bill in the
  same list is merged: the kept entry takes the higher priority and the client and assignee it
  lacks. Of two positions for one client the one set later is kept. A position, text note or draft
  on a version the kept copy also has (same `source_version_key`) moves to that version; a version
  the kept copy lacks moves with the merge, so those rows keep it. Text notes have no update
  policy, so a text note is deleted and added again with the same id, as its author.
- A pair with a row no member may move (a note whose author is now a viewer, a view of a user who
  left) is left whole and reported; the owner decides. `--dry-run` runs each pair and rolls it
  back. A second run finds nothing left.

The script is not run against production in this task. Decision 0389's order of operations
stands: dry-run merge, this script on the left pairs, then the merge.

## Consequence

- Year addresses of carried-over bills keep working after the merge, as permanent redirects that
  search engines follow.
- `app.carryover_app_rows` stays in the schema after its one use; a later migration may drop it.
- The audit log gains two actions, written only by this script.
