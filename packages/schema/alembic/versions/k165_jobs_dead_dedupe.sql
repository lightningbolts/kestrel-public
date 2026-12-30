-- Alembic revision k165_jobs_dead_dedupe: find a version's dead text job by its key (decision 0221;
-- see the .py file). The build blocks job writes for a moment; about 11,000 jobs are dead.
set local lock_timeout = '5min';
create index jobs_dead_dedupe on ingest.jobs (kind, dedupe_key)
  where dedupe_key is not null and status = 'dead';
