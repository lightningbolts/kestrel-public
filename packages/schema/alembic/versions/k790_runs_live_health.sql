-- Alembic revision k790_runs_live_health (K-790; see the .py file and decision 0742).

set local lock_timeout = '15min';
set local statement_timeout = '30min';

create index runs_live_health on ingest.runs (adapter, (coalesce(jurisdiction_id, '')), started_at desc)
  where kind = 'live';
create index runs_live_failures on ingest.runs (adapter, (coalesce(jurisdiction_id, '')), started_at desc)
  where kind = 'live' and status in ('failed', 'partial');
