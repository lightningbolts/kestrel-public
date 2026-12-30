# 0312 Text jobs queued at ingest, the text fleet on the schedule, and leases that always expire

- Date: 2026-11-28
- Task: K-234
- Supersedes: the "no `fetch_text` jobs" part of decision 0008 (point 3, "A backfill run writes
  no events and no `fetch_text` jobs"), and the two `--fetch-only` cron workers of decision 0075.

## Context

When K-234 was written, production held 925,240 bill versions, and 155,966 had text. Forty of the 52
jurisdictions had none, though their versions link to each legislature's own site.

1. **Nothing queued their text.** Decision 0008 kept backfill runs from queueing `fetch_text`,
   and every Open States state was loaded by a backfill. The only thing left to queue those
   versions was the hourly `text.backfill --backlog` (decision 0221). On the archbox stand-in
   worker it never finished: it waited for a database slot and was skipped, or the session pooler
   refused it (`EMAXCONNSESSION`).
2. **The queue moved about 1,900 jobs an hour.** The three cron text workers each run one job at
   a time and hold a connection through the fetch. The text fleet (decision 0281), which fetches
   every site at once on three connections, was merged but never put on the schedule.
3. **Nine `fetch_text` jobs stayed `running` from November 24 and 25.** A claim took an expired
   lease only through the plain order (`jobs._NEXT`), which a host-spread claim reaches only when
   no free site has a job. With 155,000 jobs pending that never happened, and the fleet claims only
   pending jobs. The leases were never taken back.
4. About 41,000 pending California jobs point at leginfo.legislature.ca.gov, which the text job
   never reads (decision 0272); they were queued before K-184.

Rule 5 is about alerts: a backfill must write no events and no deliveries. A text job writes text,
line maps, sections, diffs and follow-up jobs, and never an event (decisions 0046 and 0272), so
queueing it from a backfill fires nothing. Decision 0008 left text out of backfills only to keep
history loads from crowding out live work, which priority already handles.

## Decision

1. **Text is queued when a version is stored, in every run.** The committer queues one
   `fetch_text` job for each new version and each version whose URL changes, from any source,
   including Open States bulk and backfill loads and the legislature feeds
   (`commit_feed_versions`). URLs `hosts.no_text_job` refuses get none, as before. A live run's
   job keeps priority 5. A backfill's job takes the bill's backlog tier, `text/tiers.py`: 6 for a
   current-session bill with an action in the last 90 days, 7 for the rest of the current session,
   8 for older sessions. All of a bill's jobs go in one statement. A backfill still writes no
   events and no deliveries; the tests check both after the text jobs run.
2. **The text fleet is on the schedule.** The crontab runs `python -m kestrel_ingest.text.fleet
   --hours 1` every minute under `flock -n`. It stops after an hour so new code is picked up, and
   the lock and the one-minute schedule start it again. It replaces the two `--fetch-only` workers.
   The main text worker still runs every other text job, and fetch jobs when a site is free.
   - One claimer connection and `KESTREL_TEXT_WRITERS` writer connections (default 2), however many
     sites it fetches. `KESTREL_TEXT_CONCURRENCY` (or `--sites`) caps the sites fetched at once
     (default 200). Each site has its own thread, at one request a second or its robots.txt
     `Crawl-delay` (rules 12 and 13), and books its time in `ingest.host_pacing` for every other
     worker to see (decision 0079).
   - The fleet settles a job on a bot-challenge site before it asks for robots.txt, so such a
     site gets no request at all.
3. **The backlog is self-sufficient.** The fleet queues the backlog on its claimer connection,
   hourly and also whenever nothing is due (at most every 10 minutes), so a queue that runs dry is
   topped up without a slot of its own. The hourly `text.backfill --backlog` cron line is removed;
   the command stays for manual runs.
4. **Every claim ends expired leases first.** `jobs.expire_leases` puts a running job whose lease
   ran out back to pending, with its attempt count and its `run_after` kept (so it keeps its place
   in the claim order), or marks it dead when it has used its attempts. `claim` calls it before
   either claim order, and the fleet calls it every minute. The attempt number still fences the
   old worker.
5. **A one-off cleanup.** `python -m kestrel_ingest.text.cleanup [--dry-run]` marks dead, with the
   reason in `last_error`, every pending `fetch_text` job whose version is gone or whose URL
   `no_text_job` refuses; ends expired leases; and raises current-session jobs to their tier. It
   deletes nothing and writes no events. It is run once after the deploy; a second run is harmless.

## Consequence

- Every stored version with a readable URL has a text job from the moment it is stored. The
  backlog becomes a safety net for versions stored before this change and for dead jobs retried a
  day later (decision 0293).
- A bulk load now inserts one job row per version. That is about 200 bytes a row plus its index
  entries (the rows existed anyway once the backlog got to them). The text itself stays one object
  per distinct text in R2, about 13 KB a version; this change adds no per-line storage.
- The fleet's rate is bounded by its writers, not the sites: `publish_text` takes about 15 round
  trips (about 1 second from the archbox), so each writer publishes about 3,000 to 3,600 texts an
  hour. Two writers give about 6,000 to 7,000 an hour against today's 1,900; each added writer adds
  about 3,000 and one pooled connection. A set-based `publish_text` is still a separate change.
- On the archbox stand-in, the fleet needs three pooled connections where the two `--fetch-only`
  workers held two. Its timer replaces `kc-text-fetch-1` and `kc-text-fetch-2`, which must be
  stopped so the old workers and the fleet do not both run.
