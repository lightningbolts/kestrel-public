# 0371: Retry a failed DNS lookup, and settle text jobs one index at a time

## Context

On 2026-11-29, 10 Pennsylvania runs failed with `URLError: [Errno -5] No address associated with hostname`. The three nameservers for palegis.us answer correctly (TTL 120 seconds), so these were short outages at the source's DNS. A single failed lookup failed the whole run.

The same day, Massachusetts bulk text runs failed on statement timeouts in `text/bulk.settle`. Its update asked for `status in ('pending', 'dead')`, and `text/listings._finish_jobs` asked for pending, dead or the run's own running jobs. The partial indexes on `(kind, dedupe_key)` cover `pending` and `running` (`jobs_open_dedupe`) or `dead` (`jobs_dead_dedupe`), never both, so Postgres read all 2.2 million rows of `ingest.jobs` (1.1 GB) on each call.

## Decision

- `PoliteClient` retries a request whose host name did not resolve (a `URLError` whose reason is `socket.gaierror`) after 5 seconds and again after 30, then raises. No request reached the server, so the per-host pacing is unchanged. HTTP errors, refused connections and timeouts are not retried.
- `bulk.settle` runs one update for pending jobs and one for dead jobs. `listings._finish_jobs` runs one for open jobs (pending, or running and locked by this run) and one for dead jobs. Each fits one partial index.
- The local raw stores name each temporary file by process and thread, so two writers storing one key at once both succeed. Identical texts share a content-addressed key, and the fleet's writers run in parallel.

## Consequence

A short DNS outage at a source delays one request by up to 35 seconds instead of failing the run. A longer one still fails the run, as before. Settling text jobs reads only the jobs named.
