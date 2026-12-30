# 0018 Events, dispatcher, and instant email alerts

- Date: 2026-11-20
- Task: K-08

## Context

K-08 builds the alert path in spec section 10: the `match_event` job, `app.deliveries`, the
instant email sender, retries, and a per-rule unsubscribe link. TASKS.md cites "section 19
(email delivery)", but the technical spec has no section 19. The email and delivery rules are in
section 10 (flow, channels, message content, rules for correctness), section 4 (the
`app.deliveries` key), section 11 (tiers), and section 12 (delivery uniqueness and backfill
silence tests). The design spec says nothing about the alert email or the unsubscribe page.

These points were open:

1. Who writes `app.deliveries`, when only the web app writes `app`.
2. Where retry timing lives: `app.deliveries` had `attempts` but no time for the next try.
3. How "events on one bill within 2 minutes merge into one message" works with "instant".
4. What each rule scope key means, and the saved filter, which nothing defines.
5. How an unsubscribe link works for a reader who is not signed in.
6. What "Resend in test mode locally" means: Resend has no separate test key.

## Decision

1. **Writer.** No new writer path. `schema.sql` already grants
   `select, insert, update on app.deliveries to kestrel_ingest` ("the dispatcher") and select on
   the rule, list, membership, user, and suppression tables, and kestrel_ingest has BYPASSRLS.
   The dispatcher (`kestrel_ingest.alerts`) connects as kestrel_ingest
   (`KESTREL_INGEST_DATABASE_URL`). It applies the workspace boundaries in code: the rule's user
   must still be a member, the user and workspace not deleted, and a client guest's rule matches
   only bills on their client's list items.
2. **Event to job.** `pipeline/commit.py` sends every event through one helper,
   `_record_event`, which calls `core.record_event()` and, for a new event, inserts a
   `match_event` job (priority 2, dedupe key `match_event:<event id>`) in the same transaction
   (section 10, step 1). A backfill run records no events, so it queues no jobs; `match_event`
   also writes nothing for an event whose run is a backfill (rule 5).
3. **Matching.** Scope keys: `bills` (bill ids), `watchlists` (watchlist ids, archived lists
   excluded), `client` (client id: bills on that client's list items), `jurisdictions`
   (jurisdiction ids or abbreviations such as `wa`). Several keys are OR'ed. `min_priority` needs
   an in-scope list item with priority at or above it (1 is highest). **`filter` matches nothing
   yet**: the spec defines no saved-filter fields and no code writes one. The same holds for
   watchlists with a `saved_filter`: only their stored items count. When several of one user's
   rules match on one channel, the delivery names the fastest cadence's rule. In-app deliveries
   are stored as `sent` (the row is the bell entry).
4. **Schema change (Drizzle 0003).** `app.deliveries` gains `next_attempt_at` (null = due now)
   and `message_id` (the provider's id). No Alembic revision; K-08 leaves the
   Alembic head where k-integration has it (`k13_ingest_health`).
5. **Sender.** Pending instant email deliveries are grouped by user, rule, and bill. A new group
   waits until its oldest delivery is 2 minutes old, then goes out as one message, so events on
   one bill within 2 minutes merge. Grouping by rule too means each email's unsubscribe link
   turns off exactly the rule that sent it. The worst-case delay is about 2 minutes plus the
   5-second poll, inside the 5-minute Washington target. Cron starts
   `python -m kestrel_ingest.alerts --for 55` every minute under flock; each pass runs due
   `match_event` jobs, then due sends, so a delivery exists within seconds of the commit
   (section 10: within 60 seconds).
6. **Retries.** A failure adds an attempt and sets `next_attempt_at` 1, 2, 4, 8, then 16 minutes
   out. The sixth failure, or a 400 or 422 from Resend, marks the deliveries `failed` with
   `last_error`, for the settings page. Deliveries that failed together keep the same group and
   the same Resend `Idempotency-Key`, so a retry after a timeout that Resend did accept does not
   send twice. A paused rule or an address in `app.email_suppressions` marks the deliveries
   `suppressed`.
7. **Email client.** `kestrel_ingest/notify/email.py` posts to Resend's HTTP API with urllib (no
   new dependency): `send_email(to, subject, text, html=None, *, idempotency_key, headers=None)`
   returns the message id. K-13 can reuse it. `EMAIL_DRIVER=outbox` (the default) sends nothing.
   **Test mode:** with `EMAIL_DRIVER=resend` and `KESTREL_ENV` not `production`, it refuses any
   recipient outside `@resend.dev` (Resend's test inboxes, such as `delivered@resend.dev`), so a
   real key on a laptop still cannot reach a real person. Tests swap the transport and never
   call Resend.
8. **Message.** Subject: identifier and the lead event in plain words, plus "and N more
   updates". Body: identifier and title, legislature, each event with its chamber, the date the
   legislature acted, and the detection time in the jurisdiction's zone, the reader's positions
   and clients (a guest sees only their client), the workspace bill page link
   (`APP_URL/w/<slug>/bills/<id>`), and the unsubscribe link. Votes read "N Aye to M Nay".
9. **Unsubscribe.** The token is `base64url("<rule id>:<user id>")` plus an HMAC-SHA256 signature
   with `ALERT_UNSUBSCRIBE_SECRET`, shared by the worker and the web Worker. It does not expire.
   - `/unsubscribe/[token]` (public) shows the rule and a "Turn off this alert" button. Opening
     it changes nothing, because mail scanners open links.
   - `/api/unsubscribe/[token]` (public) takes the button's POST (303 back to the page) and the
     RFC 8058 one-click POST from the `List-Unsubscribe` and `List-Unsubscribe-Post` headers
     (200).
   - Both run as the rule's user through the shared helper (`asUser`, `inWorkspace`), so the
     existing `rules_own` policy and the workspace filter apply, with no definer function. The
     rule gets `paused_at`, which turns off that rule only, and an `alert_rule.unsubscribed`
     audit row. A user who left the workspace, or a token for someone else's rule, changes
     nothing.

## Consequence

- Public routes added: `/unsubscribe/[token]`, `/api/unsubscribe/[token]`.
- New settings: `ALERT_UNSUBSCRIBE_SECRET` (worker and web), `KESTREL_INGEST_DATABASE_URL`
  (worker), and `APP_URL`, `EMAIL_DRIVER`, `EMAIL_FROM`, `RESEND_API_KEY`, `KESTREL_ENV` on the
  worker server.
- Not built here: hourly and daily email digests (their deliveries wait as `pending`), Slack
  delivery (K-16), the settings page that lists failed deliveries and turns a paused rule back
  on, the rule editor, and bounce and complaint webhooks into `app.email_suppressions`.
- Not enforced by the dispatcher: tier limits (section 11 gives the Public tier only a daily
  digest). The rule editor should enforce them when it is built.
- Open for the owner: the fields of a saved filter, so `filter` scopes and saved-filter
  watchlists can match.
- The K-08 "test inbox within 5 minutes" check needs a Resend API key and a verified sending
  domain, so it has not run. To run it: set `EMAIL_DRIVER=resend`, `RESEND_API_KEY`,
  `EMAIL_FROM`, `APP_URL`, and `ALERT_UNSUBSCRIBE_SECRET`, give a test user the address
  `delivered@resend.dev` and a rule on HB 1710, replay the 2026-02-12 status change, and run
  `python -m kestrel_ingest.alerts`. The test
  `test_replayed_status_change_reaches_resend_test_mode` runs the same path with a fake
  transport.
