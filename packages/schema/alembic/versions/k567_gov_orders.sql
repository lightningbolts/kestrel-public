-- Alembic revision k567_gov_orders: five more governor executive order lists
-- (K-567, docs/decisions/0605-governor-orders-batch-3.md).
set local lock_timeout = '15min';
set local statement_timeout = '20min';

-- The five state lists are read once a day; two days without a good run is late (decision 0071).
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('mo-governor-eo', 'ocd-jurisdiction/country:us/state:mo/government', interval '2 days', false),
  ('ny-governor-eo', 'ocd-jurisdiction/country:us/state:ny/government', interval '2 days', false),
  ('nc-governor-eo', 'ocd-jurisdiction/country:us/state:nc/government', interval '2 days', false),
  ('va-governor-eo', 'ocd-jurisdiction/country:us/state:va/government', interval '2 days', false),
  ('wi-governor-eo', 'ocd-jurisdiction/country:us/state:wi/government', interval '2 days', false)
on conflict (adapter, jurisdiction_id) do nothing;
