# 0411 The account page is about the account

## Context

The owner found that `/account` "just lists MCP for no reason" (K-339, 2026-12-01): the page held
only "Connected assistants". Nothing said who was signed in, which workspaces they belong to, or
where their own settings live.

## Decision

1. **Sections, in order.** "Signed in as", "Workspaces", "Preferences", "Alerts", then
   "Connected assistants", unchanged. Each is a `section` with a `section-head`. The page keeps the
   title "Account", the `reading` width, and the Revoke toast.
2. **One read as the user.** `account()` in `lib/data/account.ts` reads the user's row, their
   memberships with each workspace's name, slug and plan, and counts of their own alert rules per
   workspace, in one read-only `asUser` transaction. `users_read`, `memberships_read`, `ws_read`
   and `rules_own` limit the rows, and every query also filters by the session user's id.
3. **Signed in as.** Name (when there is one), email, and "Since" the day the account was made.
   `created_at` is a `timestamptz`, so it is shown with `formatDay` in the site's default zone
   (decisions 0038, 0114), not `formatDate`, which is for stored legislative dates. Sign out is
   the account bar's own form (`/auth/sign-out`, POST); `AccountBar.tsx` is unchanged.
4. **Workspaces.** One row per membership: the name linking to `/w/<slug>`, the role from
   `ROLE_HELP` and the plan from `PLAN_NAMES` (the labels `/w` uses). With none, the `/w` empty
   line and a link to `/w`, where invitations and domain joining live.
5. **Preferences.** The footer's own `BillOpenSwitch`, with `BillOpenSync` given the saved value,
   so the account page and the footer are one setting: both save through `saveBillOpenAction` to
   `app.users.bill_open` (decision 0222). The footer switch also shows on the page; the two stay in
   step through the switch's change event.
6. **Alerts.** Alerts are per user and per workspace (`app.alert_rules`, `rules_own`). The page
   shows, read-only, how many of the reader's alerts are on and paused in each workspace, each row
   linking to that workspace's "Your alerts" page, where they are changed. The section is left out
   for a reader with no workspace. Email suppressions are not shown: the web role may only insert
   them.

## Consequence

A member sees their identity, workspaces, preference and alerts in one place. No schema change.
New sentences for the page (an introduction per section, a fuller empty line) wait for the prose
writer; the page uses labels only.
