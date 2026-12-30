-- Alembic revision k440_web_reads (K-440, decision 0498): the web reads still over a second.
-- 1. A bill list's chamber filter in one legislature or one session (countBills and the capped
--    match count in listBills, apps/web/lib/data/public.ts) counts from this index alone: the
--    chamber, then the session and the legislature, so each condition is in the index. Before,
--    Postgres read every bill of the legislature from the table (60,000 for New York on the
--    sample) to test its chamber.
-- 2. The members' vote grid (sessionVoteGrid, apps/web/lib/data/people.ts) finds the sessions of
--    the members' casts from the vote id and its session alone; before, it read the votes table.
-- 3. core.bills changes all day, and at the default thresholds autovacuum waits for a fifth of
--    its rows to change, so many pages are not all-visible and an index-only count reads the
--    table anyway. The same thresholds as core.vote_casts (decision 0279).
-- Each build holds a share lock on its table, which ingest writes, so it waits for the lock and
-- builds with room to spare (decision 0063).
set local lock_timeout = '15min';
set local statement_timeout = '30min';
create index bills_chamber_session on core.bills (origin_chamber_id, session_id, jurisdiction_id)
  where removed_at is null;
create index votes_session_of on core.votes (id) include (session_id);
alter table core.bills set (autovacuum_vacuum_insert_scale_factor = 0.02, autovacuum_vacuum_scale_factor = 0.05,
                            autovacuum_analyze_scale_factor = 0.02);
