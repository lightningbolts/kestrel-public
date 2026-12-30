-- Alembic revision k566_gov_orders: five more state governor executive order lists
-- (K-566, docs/decisions/0604-governor-orders-batch-2.md).
set local lock_timeout = '1min';

-- The five lists are read once a day; two days without a good run is late (decision 0071).
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('az-governor-eo', 'ocd-jurisdiction/country:us/state:az/government', interval '2 days', false),
  ('de-governor-eo', 'ocd-jurisdiction/country:us/state:de/government', interval '2 days', false),
  ('fl-governor-eo', 'ocd-jurisdiction/country:us/state:fl/government', interval '2 days', false),
  ('ga-governor-eo', 'ocd-jurisdiction/country:us/state:ga/government', interval '2 days', false),
  ('mi-governor-eo', 'ocd-jurisdiction/country:us/state:mi/government', interval '2 days', false)
on conflict (adapter, jurisdiction_id) do nothing;
