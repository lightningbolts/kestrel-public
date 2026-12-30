-- Alembic revision k291_hostless_claim_kind: jobs_hostless_claim leads with kind (K-291, decision
-- 0370). A text claim (jobs._FREE_HOST) takes a free host's job only when no due job with no host,
-- of the claim's own kinds, has a higher priority. The index had (priority, run_after) only, so the
-- check walked every pending job with no host and filtered on kind: 1.2 million summarize,
-- summarize_detail and related_bills jobs that no text worker claims, read on every claim, past
-- the statement timeout. With kind first, the check is one index probe per kind.
-- The build holds a share lock on ingest.jobs, which every worker writes, so it waits for a lock
-- and builds with room to spare (decision 0063).
set local lock_timeout = '15min';
set local statement_timeout = '20min';
drop index ingest.jobs_hostless_claim;
create index jobs_hostless_claim on ingest.jobs (kind, priority, run_after)
  where status = 'pending' and host is null;
