-- Alembic revision k568_gov_orders: five more governor executive order lists
-- (K-568, docs/decisions/0606-governor-orders-batch-4.md).
set local lock_timeout = '15min';
set local statement_timeout = '20min';

-- The five lists are read once a day; two days without a good run is late (decision 0071).
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('pr-governor-eo', 'ocd-jurisdiction/country:us/territory:pr/government', interval '2 days', false),
  ('al-governor-eo', 'ocd-jurisdiction/country:us/state:al/government', interval '2 days', false),
  ('ak-governor-eo', 'ocd-jurisdiction/country:us/state:ak/government', interval '2 days', false),
  ('ar-governor-eo', 'ocd-jurisdiction/country:us/state:ar/government', interval '2 days', false),
  ('ca-governor-eo', 'ocd-jurisdiction/country:us/state:ca/government', interval '2 days', false)
on conflict (adapter, jurisdiction_id) do nothing;
