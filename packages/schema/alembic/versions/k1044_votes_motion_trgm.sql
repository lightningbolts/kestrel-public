-- Alembic revision k1044_votes_motion_trgm (K-1044, decision 0912).

-- Alembic runs in a transaction, so plain `create index`, on its own so the write lock on
-- core.votes ends with this revision; the waits match decision 0063 and k1011_bills_count_idx. Reads
-- of core.votes go on during the build; the normalizer's vote writes wait for it. Only floor roll
-- calls are indexed (the floor index's own condition), and a motion is one short line, so the build
-- is about 6 s locally at 1.5 million roll calls; the extra working memory keeps the GIN build in
-- memory.
set local lock_timeout = '15min';
set local statement_timeout = '30min';
set local maintenance_work_mem = '256MB';

-- "Words in the motion" on the list of every legislature's floor roll calls: an ILIKE '%...%' on
-- the motion reads this index, so a rare word is found without walking every chamber's roll calls.
create index votes_floor_motion_trgm on core.votes using gin (motion gin_trgm_ops)
  where committee_id is null and record_kind = 'roll_call' and removed_at is null;
