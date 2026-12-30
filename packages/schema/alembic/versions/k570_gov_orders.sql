-- Alembic revision k570_gov_orders: five more governor executive order lists
-- (K-570, docs/decisions/0608-governor-orders-batch-6.md).
set local lock_timeout = '15min';
set local statement_timeout = '20min';

-- The five state lists are read once a day; two days without a good run is late (decision 0071).
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('ia-governor-eo', 'ocd-jurisdiction/country:us/state:ia/government', interval '2 days', false),
  ('la-governor-eo', 'ocd-jurisdiction/country:us/state:la/government', interval '2 days', false),
  ('md-governor-eo', 'ocd-jurisdiction/country:us/state:md/government', interval '2 days', false),
  ('nv-governor-eo', 'ocd-jurisdiction/country:us/state:nv/government', interval '2 days', false),
  ('nm-governor-eo', 'ocd-jurisdiction/country:us/state:nm/government', interval '2 days', false)
on conflict (adapter, jurisdiction_id) do nothing;
