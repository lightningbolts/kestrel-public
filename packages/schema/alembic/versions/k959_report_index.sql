-- Alembic revision k959_report_index (K-959, decision 0861): the first of three. Alembic commits
-- each revision by itself, so the build ends before the next one takes its exclusive lock.
set local lock_timeout = '10s';

-- A plain build, as in every revision here (decision 0614): pages go on reading core.lobby_reports
-- and its loaders wait. No row has a filer_key yet, so the build is one read of the table.
create index lobby_reports_state_period on core.lobby_reports (jurisdiction_id, period_start)
  where filer_key is not null;
