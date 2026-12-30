-- Alembic revision 0026: indexes for the plain job claim (see the .py file).
-- The workers write ingest.jobs all the time. Wait out their transactions, and leave time for
-- the wait plus two index builds on about 500,000 rows (decision 0063).
set local lock_timeout = '15min';
set local statement_timeout = '20min';
-- The drop comes first: it takes the access exclusive lock at the start, and the builds run
-- under it. A build first would hold a share lock that a later drop had to raise, which
-- deadlocks with a transaction that reads the queue and then inserts (a comparison request).
drop index ingest.jobs_claim;
create index jobs_kind_claim on ingest.jobs (kind, priority, run_after, id)
  where status = 'pending';
create index jobs_running_lease on ingest.jobs (locked_at) where status = 'running';
