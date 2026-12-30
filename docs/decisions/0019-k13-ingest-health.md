# 0019 Ingestion alerts and health page

- Date: 2026-11-20
- Task: K-13

## Context

K-13 asks for a push notification and an email within 30 minutes when an adapter stops. These sources leave points open or disagree:

1. TASKS.md cites spec section 19 (ingestion alerts), but the spec ends at section 17 (as decisions 0001 and 0011 found). The rules are in section 12, Operations:
   - "A health page shows each adapter's last successful run, lag behind its freshness target, and error count."
   - "An alert goes to the team's Discord when an adapter misses its freshness target twice in a row."
2. The spec names Discord. TASKS.md names a push notification and an email.
3. `ingest.freshness_targets` was empty. Decision 0015 left the Congress values to K-13. No live Washington runner is scheduled yet, and decision 0003 gives no live cadence. It says only that a busy session day takes about 30 minutes at one request per second.
4. The spec does not say what "twice in a row" counts, what "in session" means for a target, or how to keep an alert from repeating.
5. Decision 0001 made `/health` public and kept error text off it. The `/health` page ran its aggregate over all of `ingest.runs` on every request, which rule 25 forbids for a page.

## Decision

1. **Freshness targets.** Seeded by migration `k13_ingest_health` and in `schema.sql`. The values come from spec section 5, and the adapter names are the ones each runner writes to `ingest.runs`:

   | Adapter | Jurisdiction | Target | Only in session |
   | --- | --- | --- | --- |
   | `wa-wslws` | Washington | 5 min | yes |
   | `govinfo-billstatus` | Congress | 30 min | yes |
   | `us-votes` | Congress | 60 min | yes |
   | `openstates` | Oregon (decision 0014) | 6 h | yes |
   | `bill-text` (the text worker) | none (`''`) | 30 min | no |

   The spec has no target for the text worker. Cron runs it every 5 minutes, and a run with no work still succeeds, so 30 minutes means several missed runs in a row.
2. **In session** has the same meaning as K-06's `is_due`: a `core.sessions` row of the jurisdiction has `start_date` on or before today (in the jurisdiction's time zone), and `end_date` is null or not past. A target marked "only in session" is not checked otherwise, and the adapter shows "Out of session". A session with no `start_date` (the fast adapter's own biennium row) never counts as current.
3. **What counts.** Only `kind = 'live'` runs count. Backfill and replay runs are not freshness.
   - **Last success** is the `finished_at` of the newest `succeeded` live run. A `partial` run is not a success.
   - **Stale** means the last success is older than the target, or there has never been one, at a check where the target applies. `stale_checks` counts how many checks in a row found it stale.
   - **"Twice in a row"** means two health checks in a row found the adapter stale. The check runs every 5 minutes, so an alert comes at most 5 to 10 minutes after the target is missed. A single late check followed by a success sends nothing.
   - **Failing** means the last two finished live runs both have the status `failed`. This alerts at the first check that sees it, because it is already twice in a row.
4. **One alert per incident.** `ingest.health_incidents` holds one row per incident, and a partial unique index allows only one open incident per adapter and jurisdiction.
   - An incident opens when an adapter with a target becomes stale (twice) or failing. It closes at the first check where neither holds.
   - `notices` records each notice that was sent, keyed `alert:<channel>` and `recovery:<channel>`. The job sends:
     - each open incident's alert once on each channel;
     - each closed incident's recovery notice once on each channel that got the alert.
   - A failed send is retried by the next check on that channel only. Recovery notices are retried for 24 hours.
   - The snapshot and the incident changes are committed before any notice is sent. Resend gets an `Idempotency-Key` (`kestrel-health-<adapter>|<jurisdiction>|<opened_at>|<kind>`), so a crash between a send and its record cannot email twice. A push notice could repeat once in that case.
5. **Push channels.** Both are free and keyless on our side. Each one is used when its setting is present.
   - **ntfy** (`HEALTH_NTFY_URL`, optional `HEALTH_NTFY_TOKEN`). This meets the TASKS.md push requirement. The owner subscribes to the topic in the ntfy phone app. Use a long random topic name on ntfy.sh, or a self-hosted ntfy with an access token. The notices carry adapter names, times, and the last error line (at most 300 characters). They carry no customer data.
   - **Discord** (`HEALTH_DISCORD_WEBHOOK_URL`). This meets the spec's "team's Discord". Mentions are turned off.

   Pushover and similar services were set aside, because they charge for the app or need an account key.
6. **Email** goes through Resend over plain HTTP (`ResendSender` in `kestrel_ingest/health/notify.py`), from `EMAIL_FROM` to `HEALTH_ALERT_EMAIL_TO`, with `RESEND_API_KEY`. Unless `KESTREL_ENV=production`, every message goes to Resend's test inbox, `delivered@resend.dev`, so local code never emails a real person. On the worker server, set `KESTREL_ENV=production` in `/etc/kestrel/worker.env` to send real alerts.
   - `EmailChannel` calls any function with K-08's signature, `send_email(to, subject, text, html=None, *, idempotency_key) -> str`. `ResendSender` is a stand-in of about 40 lines. After K-08 merges, pass `kestrel_ingest.notify.email.send_email` to `EmailChannel` in `channels_from_env` and delete `ResendSender`.
7. **The job.** `python -m kestrel_ingest.health` runs every 5 minutes from cron, through `infra/worker/run.sh` and under `flock`. It connects as `kestrel_ingest` (`KESTREL_INGEST_DATABASE_URL`). It writes only `ingest` tables. It exits 1 when a send failed, so the cron log shows the failure.
8. **The page.** `/health` stays public (decision 0001). It now reads `ingest.adapter_health`, the snapshot of the latest check, one row per adapter. The page shows:
   - each adapter's status, last success, target, lag, and failed runs in the last 24 hours;
   - a list of the failed and partial runs in the last 24 hours, newest first;
   - its as-of time (the check time) and its source.

   It shows no error text. Error text appears only in the alerts, which go to the team. The web role can read `adapter_health` but not `health_incidents`. The page runs one small query on a table of a few rows (rule 25).

## Consequence

- **Washington will alert once a dated session is current.** No live `wa-wslws` cron entry exists yet. Once a `core.sessions` row for Washington has dates that cover today (from the Open States backfill, or the 2027 session), the health check will report `wa-wslws` as stale until a live runner is scheduled. The 5 minute spec target is also tighter than the roughly 30 minute busy-day run in decision 0003. The owner should choose the live cadence, and possibly a realistic target, when that runner is scheduled. A target change is a one-row migration.
- **Oregon may brush its target.** K-06 starts an in-session run about every 6 hours, which equals the 6 hour target, so a slow scrape can leave the last success a little over 6 hours old. The two-check rule absorbs up to 10 minutes. If alerts prove noisy, run K-06 more often in session rather than loosening the spec target.
- **Nothing watches the watcher.** If cron or the health job stops, no alert is sent. The `/health` page's as-of time shows it. An external uptime check of `/health`, or an ntfy or healthchecks-style heartbeat, is a later step.
- The `/health` page no longer lists adapters that only have backfill runs.
- K-13's live check ("an adapter stopped on purpose sends a push notification and an email within 30 minutes") needs the worker server with the settings above. It is not done yet, so K-13 stays open in TASKS.md.
