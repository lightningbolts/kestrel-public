-- Alembic revision k326_votes_list_idx (K-326, decision 0399).
-- The normalizer writes core.votes all the time. Wait out its transactions, and leave time for
-- the wait plus the index build (decision 0063).
set local lock_timeout = '15min';
set local statement_timeout = '30min';
-- The floor vote list (/votes): one chamber's floor roll calls, newest first, counted from this
-- index alone and paged in its order, with no committee roll call to read and drop.
create index votes_floor_roll_calls on core.votes (chamber_id, voted_on desc, voted_at desc nulls last, id desc)
  where committee_id is null and record_kind = 'roll_call' and removed_at is null;
