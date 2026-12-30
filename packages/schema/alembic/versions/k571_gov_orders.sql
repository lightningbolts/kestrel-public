-- Alembic revision k571_gov_orders: four more governor executive order lists
-- (K-571, docs/decisions/0609-governor-orders-batch-7.md).
set local lock_timeout = '15min';
set local statement_timeout = '20min';

-- The four state lists are read once a day; two days without a good run is late (decision 0071).
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('sc-governor-eo', 'ocd-jurisdiction/country:us/state:sc/government', interval '2 days', false),
  ('ut-governor-eo', 'ocd-jurisdiction/country:us/state:ut/government', interval '2 days', false),
  ('vt-governor-eo', 'ocd-jurisdiction/country:us/state:vt/government', interval '2 days', false),
  ('wv-governor-eo', 'ocd-jurisdiction/country:us/state:wv/government', interval '2 days', false)
on conflict (adapter, jurisdiction_id) do nothing;
