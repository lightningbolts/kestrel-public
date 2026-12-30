# 0696 Alert history and every rule that matched

- Date: 2026-12-09
- Task: K-716

## Context

The owner asked for a way to see every past alert and which alert setting produced each one.
The alert bell lists only the newest 20 in-app alerts, and nothing listed email or Slack alerts
after they went out. `app.deliveries` keeps one row per user, event, and channel (rule
"Delivery uniqueness"), and its `rule_id` names one rule: the fastest cadence's when several of
the user's rules matched on one channel (decision 0018). The other matching rules were not
recorded. The spec does not describe an alert history.

## Decision

1. **Every matching rule is recorded.** A new table, `app.delivery_rules (delivery_id, rule_id,
   workspace_id, user_id)`, holds every rule that matched each delivery. The dispatcher
   (`alerts/match.py`, as `kestrel_ingest`) writes it in the same transaction as the deliveries,
   only for deliveries it just inserted. Row-level security: a user reads their own rows in a
   workspace they still belong to (`delivery_rules_own`); the web role may only read.
   `app.deliveries.rule_id` stays as it is, for the sender's grouping and unsubscribe link.
2. **Backfill.** The migration copies each earlier delivery's own `rule_id` into
   `app.delivery_rules`; that rule did match. Other rules that also matched an earlier delivery
   were never recorded and cannot be derived now, because rules and lists change after the fact,
   so the history names only the one rule for alerts before this change (87 deliveries in
   production on 2026-12-09).
3. **The page.** `/w/[ws]/alerts`, "Alert history": the signed-in user's alerts in this
   workspace, newest first, one row per event. The dispatcher writes a user's deliveries for one
   event on every channel in one statement, so they share `created_at`; the page groups by
   `(created_at, event_id)` and pages by keyset on that pair through the new
   `deliveries_history (user_id, workspace_id, created_at desc, event_id desc)` index, 25 rows a
   page, with Older and Newest on the shared Pager. Each row: the bill, the event in the bell's
   words (`eventText`), when the alert was made in the reader's own zone (decision 0676) and the
   legislature's action date, each channel with how the send went (waiting to send, failed, not
   sent), and every matching rule as "<kind>: <what it watches>", linked to its section of Your
   alerts (the Slack tab for a Slack rule), with "turned off" or "removed" when it no longer
   sends. Filters: one alert setting (a menu of the user's rules that produced an alert, read
   through `delivery_rules_rule`), or one bill ("Only this bill"). No date filter: the reader's
   zone is not known on the server, and Older pages cover it.
4. **Links.** The bell's "See all alerts" opens the history of the workspace on screen (it
   opened Your alerts before). Your alerts links it in its first line. Each alert email's footer
   links the reader's history in that workspace. Slack messages do not: a Slack post is the
   firm's, and the history is personal.

## Consequence

- Removing a rule in the web app pauses it and clears its event types instead of deleting it, so
  its alerts stay in the history. A rule deleted by other means takes its deliveries with it
  (`on delete cascade`, unchanged).
- A delivery made by a worker still running the older dispatcher after the migration has no
  `app.delivery_rules` row; the page also reads `app.deliveries.rule_id`, so it still names that
  rule.
