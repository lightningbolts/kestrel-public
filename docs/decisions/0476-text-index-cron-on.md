# 0476 Turn on the bill text search index job

## Context

K-385 (decision 0448) built the bill text search index and left its cron line commented out until
the first backfill ran and the owner agreed. The owner approved the index on 2026-12-02. The
production backfill ran on the archbox from 2026-12-03 02:02 to 13:03 UTC on merged code: 432,436
bills, 836,424 versions indexed (1,029,228 chunks, 8.9 GB of text read from R2), 34 failed on R2
500 and 503 answers, and 10 skipped.

Since the backfill started, the triggers on `core.bill_versions` and `core.bills` have queued an
`index_text` job for every new, changed or removed text, so nothing written since is lost; the jobs
wait for the job runner.

## Decision

The crontab's `text.search_index --jobs` line is on, every 5 minutes at minute 3, under its own
flock and the database slot like the other text jobs.

## Consequence

New and changed bill text is searchable within about 5 minutes of its text being stored. The 34
versions that failed on R2 errors are indexed by the next `--backfill`, which skips versions
already indexed with the same text.
