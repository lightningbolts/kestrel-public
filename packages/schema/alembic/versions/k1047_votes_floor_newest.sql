-- Alembic revision k1047_votes_floor_newest (K-1047, decision 0914).

-- Plain `create index` in Alembic's transaction, alone in its revision so the write lock on
-- core.votes ends with it; the waits match decision 0063. Reads go on during the build, which is a
-- few seconds for production's 500,000 roll calls.
set local lock_timeout = '15min';
set local statement_timeout = '30min';
set local maintenance_work_mem = '256MB';

-- Every legislature's floor roll calls, newest first: the list is read from the page's place until
-- the page is full, whatever the number of chambers.
create index votes_floor_newest on core.votes (voted_on desc, voted_at desc nulls last, day_seq desc nulls last, id desc)
  where committee_id is null and record_kind = 'roll_call' and removed_at is null;
