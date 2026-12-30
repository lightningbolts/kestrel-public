-- Alembic revision k908b_statute_roots (K-908, decision 0809).

-- A plain build holds SHARE on core.statute_nodes until this revision commits.
-- Reads continue and writes wait only for this build. Fail after 10 seconds waiting
-- for the lock and allow up to 10 minutes for the statement on throttled storage.
set local lock_timeout = '10s';
set local statement_timeout = '10min';

-- LAW_SQL counts sections under live titles and finds the most recently changed title.
create index statute_nodes_roots on core.statute_nodes (jurisdiction_id, changed_at desc)
  include (section_count, last_run_id) where depth = 0 and removed_at is null;
