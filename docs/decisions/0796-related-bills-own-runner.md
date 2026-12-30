# 0796 Drain the related-bills rebuild on its own runner

- Date: 2026-12-19
- Task: K-893
- Builds on decisions 0763, 0687, 0093 and 0366, technical spec section 9 (M3)

## Context

K-855 (decision 0763) moved signatures to `k855-minhash-v2` and queued the rebuild at priority 9,
expecting "the existing text worker drains them at its usual pace". It does not. Measured in
production on 2026-12-19:

- `core.bill_minhash`: 300,331 bills still `k54-minhash-v1`, 138,488 on v2. The candidate read
  only compares v2 signatures, so cross-state matching covers about a third of the corpus: only
  3,114 bills have a cross-state row.
- 301,622 `related_bills` jobs are pending at priority 9. In the last 30 hours about 40
  `related_bills` jobs finished per hour, and none at priority 9 in the last 6 hours.
- One `related_bills` job takes about 1.1 s (p50) and 2.1 s (p90). It is CPU and database only,
  with no rate-limited host.
- The single `text.worker` process (crontab `*/5`, `flock -n /tmp/kestrel-text.lock`,
  `--limit 1000`) shares its run with `fetch_text` jobs throttled to 1 request per second per
  host. Its current run has lasted over 2 hours. Priority 9 effectively never runs.

## Decision

- `text.worker` gets a `--related-only` flag, symmetric to `--fetch-only`: it runs only
  `related.KIND` jobs through `run_pending`, with no `spread_hosts`, no model passes, and no
  `record_due_dates`, on the same leased connection and store. It stops after `--limit` jobs.
- The main text worker still runs `related_bills` jobs. Live jobs (priority 6) are claimed in
  priority order, and jobs are claimed with row locks (`SELECT ... FOR UPDATE SKIP LOCKED`), so two
  workers never run one job.
- `infra/cron/crontab` adds one line near the text worker, every 10 minutes under its own lock
  `/tmp/kestrel-related.lock`, `--related-only --limit 3000`, logging to `related.log`. A second
  process on the archbox may run the same command during the drain; the row locks make that safe.

## Consequence

- The expected drain is about 3,000 jobs an hour (3000 jobs every 10 minutes, 1.1 s to 2.1 s each
  stays well under the window), so roughly 4 days for 301,622.
- Watch `core.bill_minhash` version counts (v1 falls as v2 rises) and the cross-state
  `related_bills` rows. Decision 0763's "the existing text worker drains them at its usual pace"
  no longer holds; this runner drains them instead.
