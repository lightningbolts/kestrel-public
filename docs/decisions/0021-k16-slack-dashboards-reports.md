# 0021 Slack alerts, workspace dashboards, and reports

- Date: 2026-11-20
- Task: K-16

## Context

K-16 adds three features: Slack as an alert channel, the workspace dashboard, and reports in PDF, Word, and CSV. It also asks that K-17's Word export of a draft run on the report pipeline, and that K-13's health email go through `notify.email`. These sources leave points open:

1. TASKS.md cites spec section 19 (report generation). The spec ends at section 17, as decisions 0011 and 0019 found. The rules used here are:
   - Section 7: the workspace dashboard panels and the "Report" definition.
   - Section 10: the Slack channel.
   - Section 12: the jobs.
   - AGENTS.md rules 2, 15, 16, 24, and 25.
2. The spec places workspace insights in `ml.ws_pipeline`. The schema already had `app.ws_pipeline` with row-level security, and a client's guest must see only their client's counts.
3. The spec's "session deadlines" are `core.session_cutoffs` in the schema.
4. The spec does not say how a Slack webhook URL is protected, who may connect a channel, or how one event matched by several rules posts to one channel.
5. AGENTS.md asks before adding a PDF dependency over 1 MB, a copyleft one, or one that calls the network. The usual choices are WeasyPrint (Pango and Cairo) and ReportLab (several MB).
6. The worker role (`kestrel_ingest`) bypasses row-level security. Amendment drafts are `app` data that only the web app reads and writes (rule 2).

## Decision

### Slack

- Kestrel posts through incoming webhooks only. There is no OAuth and no bot token.
- Owners and admins connect a channel by pasting its webhook URL on Members and settings, then Slack alerts.
  - The `slack_manage` policy already limits connections to them.
  - The web app checks the URL the same way the dispatcher does: https, `hooks.slack.com`, a path under `/services/`, and no port or user info.
- The URL is stored as `pgp_sym_encrypt(url, SLACK_WEBHOOK_KEY)`. The key is a secret on the web Worker and the worker server. The URL is never shown again.
- A Slack rule belongs to the admin who made it (`rules_own`). It always uses the instant cadence. Its scope is the chosen lists, or one client, or every list in the workspace.
- The K-08 dispatcher sends Slack posts from the same deliveries, with the same uniqueness, retries, and backoff (`alerts/slack_send.py`).
  - Pending instant Slack deliveries are grouped by channel and bill, so one event matched by three rules gives one post per channel.
  - Before sending, the sender suppresses a delivery, recording the reason in `last_error`, when:
    - the rule is paused;
    - the channel is turned off;
    - the channel belongs to another workspace (no policy ties the rule's channel to its workspace, so the sender checks);
    - the rule's owner has left the workspace;
    - the owner is a client guest.
  - The matcher also skips guests' Slack rules. A channel is shared, and a guest's scope is enforced per user, not per channel.
- Test mode works like email:
  - `SLACK_DRIVER=outbox`, the default, posts nothing.
  - Outside `KESTREL_ENV=production`, the webhook driver refuses any URL not in `SLACK_TEST_WEBHOOK_URLS`, and the refusal is a permanent failure.
  - Slack offers no idempotency key, so a post whose response is lost may repeat once on retry.

### Workspace dashboard

- `app.ws_pipeline` and the new `app.ws_panels` stay in `app`. They are not in `ml`, because the policy `app.can_read(workspace_id, client_id)` must apply to them.
- The `kestrel_ingest` insights job writes both tables. It runs every 10 minutes for Team and Firm workspaces.
- The job writes one set of rows per client, with a null client for bills that have none. The web app merges them for the whole-workspace view and counts each bill once.
- The panels are:
  - pipeline: stage by position, plus moves forward this week;
  - this week: hearings, possible committee votes, and cutoffs in the next 7 days;
  - movers;
  - position scoreboard;
  - stale: open bills with no action in 21 days while the session runs.
- Backfill events never count as moves.
- Movers reads `ml.predictions`, so it stays empty, and says so, until odds exist after the pilot (spec section 9).
- Every panel shows "As of <time>, from <source>" for each source and "Counted <time>".
- Every count links to `/w/<ws>/insights/bills`. That page reads the bill ids from the same precomputed rows, then loads only those bills.
- The panels are tables, so the 20-bill chart rule never applies.
- Opening the page runs only key lookups (rule 25).

### Reports

- A report is a saved query (lists and positions, optionally one client) plus a template (`bill_status` or `weekly_activity`) and a format.
- "Run now" inserts one `render_report` job in `ingest.jobs` and one `app.report_runs` row. The new `report_runs_insert` policy allows editors and up, for themselves, for a report in the same workspace. The web role may insert only the run's id, workspace, report, job, input, and requester. It cannot set status or the file key.
- The report worker (`python -m kestrel_ingest.reports`, every minute under flock) does three things:
  - It renders queued runs and writes `reports/<workspace>/<run>.<ext>` to the R2 bucket `kestrel-reports`.
  - It records `render_ms` and `last_error`.
  - It queues scheduled runs, one per schedule slot. A unique key on (report, scheduled_for) keeps a slot from running twice.
- Schedules are five-field cron in Pacific time. Scheduled reports need the Team or Firm plan.
- The download route `/w/<ws>/reports/runs/<id>/file` is not public. It checks membership through row-level security and the workspace filter. A guest may download only reports shared with their client. The key must sit under the workspace's own prefix. Anyone else gets the same 404 as for a missing run.
- The web app reads files through the R2 binding `REPORTS`, or through `REPORTS_LOCAL_DIR` in development.
- Word files are written with the standard library's `zipfile`, with no python-docx.
- PDF uses an in-house writer of about 240 lines (`reports/render_pdf.py`). It uses the standard Helvetica fonts with their published widths, WinAnsi text, wrapped table cells, a header row repeated on each page, and "Page n of N" footers. No dependency is added, so the dependency question does not arise. The cost is that a character outside cp1252 prints as "?".
- Measured on the local development machine, a 50-bill report rendered within the 60-second budget in every format:
  - `bill_status`: PDF 0.083 s, Word 0.018 s, CSV 0.015 s.
  - `weekly_activity`: PDF 0.029 s, Word 0.017 s, CSV 0.014 s.
  - These times are not from the production worker server, which has not been provisioned.

### Draft Word export (K-17)

- The worker never reads `app.amendment_drafts`. The web app computes the amendment lines under the member's own row-level security and stores a snapshot on the run (`report_runs.input`): the draft's title, bill, version, client, status, and effect statement; each line's heading, page, line, and text; and the source.
- The snapshot is not stored in the job payload, because the web role can read every job.
- Each draft has one hidden report of kind `amendment_draft`. It is never shared with a client's guests, and each export is a run of it. The draft page lists the latest exports.
- Exports require the Firm plan and an editor role or higher, like drafting itself.
- This export does not include the redline PDF.

### Health email

- K-13's email channel now calls `notify.email.send_email`, which is the same Resend client and test-mode guard as alerts. ResendSender is deleted.

## Consequence

- New secrets:
  - `SLACK_WEBHOOK_KEY` (web Worker and worker server).
  - `SLACK_DRIVER=webhook` and `KESTREL_ENV=production` on the worker server for real posts.
  - `R2_REPORTS_BUCKET` on the worker server.
  - The `kestrel-reports` R2 bucket, bound as `REPORTS` in `apps/web/wrangler.jsonc`.
- Rotating `SLACK_WEBHOOK_KEY` requires re-encrypting `app.slack_connections`.
- `app.ws_pipeline.bill_ids` and `moved_bill_ids` are `not null` with no default. The migration fills existing rows with an empty array, then drops the default. drizzle-kit 0.31 `pull` misreads any array default (`'{}'::uuid[]` comes back as `'{""}'`), which would fail the Drizzle snapshot check. The schema test's positional insert into `ws_pipeline` now names its columns.
- Two cron entries were added (reports each minute, dashboards every 10 minutes). The Slack posts go out through the existing alert dispatcher entry.
- K-16's "Done when" asks for two checks that this task could not run: the render time on the worker server, and an instant alert reaching a Slack test channel. Both need the owner's infrastructure, so K-16 stays unchecked in TASKS.md.
