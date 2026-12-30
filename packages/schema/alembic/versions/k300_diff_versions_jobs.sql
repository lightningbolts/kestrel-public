-- Alembic revision k300_diff_versions_jobs (K-300, decision 0375). A text publish drops the diff of
-- two versions that are no longer neighbours unless a reader asked for it, which it finds by the
-- pair's diff_versions job in any status (text.fetch.DROP_NEIGHBOUR_DIFFS, decision 0050). The two
-- dedupe_key indexes are partial by status (open, dead), so the check read all of ingest.jobs on
-- every publish: the database's largest reader of disk in production (7.7 s a call, 344 million
-- blocks). Only a reader's request makes a diff_versions job, so this index stays small.
-- The build holds a share lock on ingest.jobs, which every worker writes, so it waits for a lock
-- and builds with room to spare (decision 0063).
set local lock_timeout = '15min';
set local statement_timeout = '20min';
create index jobs_diff_versions on ingest.jobs (dedupe_key) where kind = 'diff_versions';
