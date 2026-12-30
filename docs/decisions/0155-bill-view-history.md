# 0155 Bill view history in the workspace

Date: 2026-11-26

Task: K-159.

## Context

The owner asked for a tracker in the workspace that keeps the history of the bills a person viewed (2026-11-26). The spec and the design spec are silent: the only related state is `app.seen_marks`, which keeps one user's last look at each bill for the "new since you last looked" highlight (decision 0040), not a history. The owner chose these rules when asked:

- **Who sees it:** each person sees their own history, and there is also a Team view.
- **What counts:** every bill page a signed-in member opens, the public bill page included.
- **Retention:** kept forever. A user can still clear their own.
- **Where:** a folder in the tree with its own page, a strip on the workspace home, and recent bills in the search dialog.

## Decision

1. **`app.bill_views`** (Drizzle migration 0012) holds one row per visit: user, workspace, bill, surface (`workspace` or `public`, a `text` with a `CHECK`), and `viewed_at`. A reload or another open of the same bill within 30 minutes moves the visit forward instead of adding a row (`VISIT_MINUTES` in `apps/web/lib/data/views.ts`), so the count reads as visits, not page loads. A prefetch is not a visit. No row is ever pruned.
2. **Row-level security.** Each user reads, writes, moves, and deletes only their own rows, in a workspace they belong to. Owners, admins, and editors also read the rows of members who are not client guests. Viewers and client guests read only their own, even when they ask for the Team view. A client guest's views never appear in the Team view, because a firm should not read its client's browsing.
3. **A public bill page visit** goes into the reader's current workspace: the workspace in the `kestrel_ws` cookie (HTTP-only, set by `middleware.ts` on each workspace page) when they still belong to it, else the workspace where they last recorded a visit, else the first one they joined. A reader in no workspace records nothing. A failed record is logged and never fails the page.
4. **Recently viewed** (`/w/[ws]/history`, a folder under All tracked bills) lists one row per bill under serif day headings by last visit: the bill number (with the `--hl` highlight when something happened since the visit), title and last action, stage, new actions since the visit, tracked or not, the number of visits and the first one, and the time of the last. Four figures sit over the toolbar: bills viewed, visits, bills opened in the last 7 days, and bills changed since the last visit; the first and last link to the bills behind them. Filters: All, Changed since, Tracked, Not tracked, and a search by bill number or title. It pages 50 bills at a time by a keyset cursor (last visit time and bill id). The day headings and times use the zone of the bills' legislature, or Washington's when they span several (decision 0114).
5. **Team** (editors and up) shows the same rows across members, with each viewer's initials, and a member menu to show one member's views.
6. **Clearing.** Yours has Remove on each row and Clear history behind a confirmation. Both delete only the reader's own rows. Clearing writes no audit row: the audit log is for changes to shared workspace data (spec section 6), and a person's own history is not that.
7. **The home strip** ("Pick up where you left off") shows the reader's last 6 bills as cards, and the search dialog lists the same bills as "Recently viewed" before the reader types, inside a workspace only.

## Consequence

- One small write per bill page view. The page reads it nowhere, so it adds no work to the page itself.
- The Team view tracks which bills people open. The owner chose this, and the page says who can see it. A guest's privacy from the firm is kept by rule 2.
- History grows without bound. The table has two indexes (workspace, user, time) and (workspace, bill, time); the page reads one user's or one workspace's rows by index and pages by keyset.
- A user who leaves a workspace keeps their rows there, and the Team view no longer shows them, because the policy checks their membership.
