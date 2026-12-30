set local lock_timeout = '10s';
set local statement_timeout = '10min';

-- Latest qualifying bill fetch including first loads (0808).
create index if not exists runs_bill_fetch on ingest.runs (adapter, jurisdiction_id, finished_at desc)
  where (kind = 'live' or (kind = 'backfill' and adapter <> 'openstates'))
    and status in ('succeeded', 'partial') and finished_at is not null;
