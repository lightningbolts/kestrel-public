-- Alembic revision k734_lobby_reports_idx (K-734; see the .py file and decision 0710).

set local lock_timeout = '15min';
set local statement_timeout = '30min';

-- Newest period first with no name filter, and the three text or array filters. The subject
-- index is partial: a removed report is never returned, so it need not be indexed.
create index lobby_reports_period_id on core.lobby_reports
  (period_start desc, period_end desc, id) where removed_at is null;
create index lobby_reports_client_trgm on core.lobby_reports
  using gin (client_name_raw gin_trgm_ops) where removed_at is null;
create index lobby_reports_filer_trgm on core.lobby_reports
  using gin (lobbyist_name gin_trgm_ops) where removed_at is null;
create index lobby_reports_subjects on core.lobby_reports using gin (subjects)
  where removed_at is null;
