# 0872 Who may read a bill alert

- Date: 2026-12-22
- Task: K-975

## Context

A row of `app.deliveries` could be read by its user alone, whatever had happened since. Someone who left a workspace, was removed, or became a client guest could still read its bill alerts, or alerts on another client's bills. The bell hid workspaces the user had left, through the policy on `app.workspaces`, but not another client's bills. Decision 0845 closed the same hole for `app.rule_deliveries`.

## Decision

### The rule

A bill alert is readable, and can be marked read or unread, only by its own user:

- while they belong to the workspace it came from, in any role but client guest; or
- as a client guest, while its bill is on an open list of their own client in that workspace. An archived list does not count.

A member keeps every alert of theirs, instant or daily, including one from a rule or list since archived, paused, or removed. Someone who rejoins reads their old alerts again. No row is deleted or changed.

**No workspace left to check.** `workspace_id` is required and has a foreign key, so a delivery always has a workspace row. For a workspace marked deleted, the policy still goes by membership, and the bell, count, and history leave it out, both as before. No membership means no access: nothing falls back to "the user's own".

### Row-level security

`deliveries_own` (select) and `deliveries_mark_read` (update) carry the same full test. The update policy cannot lean on the select policy: Postgres holds an `UPDATE` that reads no column to the update policy alone.

`app.member_workspaces()`, `app.guest_workspaces()`, and `app.guest_clients()` return the signed-in user's memberships as arrays. Policies call them as `(select ...)`, so each runs once per query. Three details keep the plans good, and changing one brings back a slow plan:

- `case` instead of `any (...) or (...)`: the arrays stay out of index conditions. Otherwise the planner read the user's whole history and sorted it.
- `(case ... end) is not null`: the planner then expects nearly every row to pass. As a bare boolean it expected half, and the history page could still flip to the slow plan.
- `offset 0` in the guest's test: it stays a lookup per row. Otherwise Postgres could read the client's whole list, and every event key, first.

`delivery_rules_own` admits the same rows as before (any current member), in the once-per-query form. A row there names a user's own rule and a delivery's id, not a bill, so it has no client test.

### The app's own check

`apps/web/lib/db/deliveries.ts` holds the same rule as SQL fragments (rule 16). The bell's list, its count, and every mark use them for all of a user's workspaces; alert history and the attention page's failed deliveries use the guest test beside the workspace `inWorkspace` bound. The tests run the fragments as a superuser, where no policy applies.

### Email and Slack

A queued email now also stops for a client guest whose client no longer has the bill on an open list (`suppressed`, "not on the client's lists"). It already stopped for someone who left. Slack already stopped for both, since a client guest never posts to Slack (decision 0021); a test now covers a post that was queued first.

### Every reader of `app.deliveries`

From `git grep`:

| Reader | How it follows the rule |
| --- | --- |
| `lib/data/inbox.ts` (bell, `/api/inbox`, marks) and `lib/data/account.ts` (header count) | Policy and the app's check |
| `lib/data/alertHistory.ts` | Policy, bound workspace, and the guest test |
| `lib/data/triage.ts` (attention page and alert coverage) | Policy, bound workspace, and the guest test |
| `lib/data/activity.ts` ("Alerted" mark) | Policy, bound workspace, and only bills already in the reader's feed |
| `alerts/send.py`, `alerts/slack_send.py` | Checked at send time |
| `alerts/match.py`, `alerts/holds.py` | The dispatcher writes rows and releases held ones; it shows them to no one |
| `acceptance/wa.py`, `benchmark/collect.py` | Operator checks and timing; no user reads them |

The calendar feed and the assistant's and MCP tools do not read `app.deliveries`.

## Consequence

- The migration changes three policies and adds three functions. It reads and rewrites no row, and gives up after 5 seconds if it cannot get the lock; run it again if so.
- A client guest's bell and history cost more than before, because each alert's bill is now checked. The worst case is a guest with thousands of old alerts and nothing on an open list: every alert is checked before the page comes back empty.
- `rule_deliveries_mark_read` (decision 0845) tests membership only, so a client guest's direct `UPDATE` with no `WHERE` could set `read_at` on their own rule alerts about another client's rulemaking. It shows them nothing, and this task leaves it.
