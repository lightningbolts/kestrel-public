# 0352 Idaho live runs fetch only what changed

- Date: 2026-11-29
- Task: K-274
- Builds on: decisions 0245 (the Idaho status list), 0149 and 0150 (fast adapters), 0341 to 0344
  (the Colorado, Michigan, Kansas and Connecticut passes)

## Context

Production showed about 7 `id-legislature` runs on 2026-11-29, each about 932 seconds, 211
requests, 210 bills counted as changed and 6 database connects, nearly all with
`stopped_for_time`.

- **Those were the first backfill's runs, not live polls.** `fast.run_cycle` sets a deadline only
  for a run whose kind is `backfill` (900 seconds, `BACKFILL_SECONDS`), so only a backfill run can
  stop for time, and 932 seconds is that budget plus the chunk in flight. The tracked sessions
  (2025 and 2026) hold about 1,500 measures. Seven runs of 210 is about the whole backfill, and
  every measure of a backfill is new, so every one counts as changed. The backfill's progress is
  saved after each 25-measure chunk, so it did not restart.
- **No bill counts as changed when nothing changed.** On the recorded fixtures, parsing a page
  twice gives the same `content_hash`. A run that reads every measure again over unchanged pages
  writes no event, and the committer counts every one `unchanged` (rule 4).
- **The time is our own database writes.** On the fixtures against a local database, parsing
  takes under 1 ms a measure. A new measure costs about 25 database round trips, and an
  unchanged one re-read about 11 (find, relink checks, rollback, plus its raw object). In
  production, 210 requests at 1 a second take about 210 seconds. The rest of the 932, about 3.4
  seconds a measure, is round trips to the pooler.
- **The live design was already incremental, but slow to catch what the list hides.** A live run
  reads each tracked year's status list (3.5 MB, no ETag or Last-Modified) and reads only the
  measures whose row changed (decision 0245). A status does not move for every action, though,
  and only 2 measures a run were re-read to catch that, about 190 a day at the 15-minute pace.
  So a missed change could wait a week. Each of those re-reads also paid the full committer cost.
  Last year's list was also read on every run, all through this year's session.

## Decision

1. **A page digest stands in for a conditional GET.** `parse.page_digest` hashes exactly what
   `parse_bill` reads: the three `bill-table` tables and the version links before `</main>`. The
   WordPress frame, with its per-request nonce, is outside it. The cursor keeps `pages`, the
   digest of each measure's page as last committed without error. When a fetched page has that
   digest, it is not stored, parsed or committed, and the run counts it `pages_unchanged`. This is
   the same rule the list's measure table already follows (rule 4). `PAGE_DIGEST_VERSION` is part
   of the digest. Bump it when `parse_bill` changes, so every page reaches the committer once more.
2. **A larger rotation.** Each in-session live run re-reads 10 measures (`ROTATE_IN_SESSION`),
   and the daily run out of session re-reads 50 (`ROTATE_OUT_OF_SESSION`). The order is: rows
   changed in the last 3 days first, then measures of a session open today, then the rest. Within
   each group the longest unread goes first. Because of item 1, an unchanged measure costs one
   request and no database work. Rotated measures are written as live, so a missed change raises
   its events.
3. **Retries are capped.** A run retries at most 10 measures from each failed queue (`retry` and
   the backfill's `quiet`), counted as `RETRY_PER_RUN`, fewest attempts first and then by key. The
   rest wait for the next run, counted as `retries_waiting`. `RETRY_LIMIT` (10 attempts) still
   drops a measure and reports it. A measure whose row changes again is read at once, outside the
   cap.
4. **A closed session's list is read once a day in session.** While the run is in session, a
   tracked year whose own `core.sessions` row does not cover today has its list read on the first
   run of each local day only (`listed_on`, counted `list_not_due`). Out of session, the run is
   daily anyway.
5. **Nothing is read back from the raw store.** A measure page can change at any time, and its
   roll calls are inline, so no part of it is immutable. Item 1 avoids storing a copy that
   cannot have changed, which is the gain decision 0341 got from read-back.

## Measured on the recorded fixtures (12 measures, local database)

| Run | Requests | Pages to the committer | Round trips |
| --- | --- | --- | --- |
| Quiet poll, before (rotation 2) | 3 | 2 | 47 |
| Quiet poll, after (rotation 10) | 11 | 0 | 26 |
| List forgotten, every measure re-read, before | 13 | 12 | 156 |
| The same, after (pages known) | 13 | 0 | 29 |
| March 11 live run (4 changed, rotation 2), before | 7 | 6 | 176 |
| The same, after | 7 | 4 | 155 |

The round trips left on a quiet run are the run's own bookkeeping: start, cursor, session
checks, and close. At the archbox's 56 ms to the pooler, a quiet in-session poll is about 11
requests at 1 a second (plus the 3.5 MB list download) and about 1.5 seconds of database time,
so well under a minute. A poll after a day's journals post adds one request and one commit for
each measure whose status moved, and nothing more.

## Consequence

- Rules 3 to 5 hold. A page is skipped only when its parsed input is byte for byte the one last
  committed, so the committer would write nothing. A changed page is stored raw before it is
  parsed. Backfill runs are unchanged, and a measure that failed in the backfill is still retried
  as a backfill.
- At 10 a run every 15 minutes, the rotation covers the about 760 measures of a session in under
  a day. At 50 a day out of session, it covers both tracked years in about a month.
- If `content_hash` or the shared normalizer changes without a bump of `PAGE_DIGEST_VERSION`, an
  unchanged page is not rewritten until it changes. This is the same as the list digest and the
  adapters that use 304 answers (decision 0150).
- The 15-minute pace is set in `fast/registry.py` and `infra/cron/crontab`, which this task does
  not edit. A 5-minute pace is now cheap (a quiet poll is about 11 requests). K-286, or the owner,
  can change it there.
- The cursor grows by one 20-character digest a measure (about 40 KB for two sessions).
