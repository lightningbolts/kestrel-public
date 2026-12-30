-- Alembic revision k569_gov_orders: the Connecticut and Hawaii governor orders (K-569,
-- docs/decisions/0607-governor-orders-batch-5.md).
set local lock_timeout = '15min';
set local statement_timeout = '20min';

-- Connecticut and Hawaii are read once a day; two days without a good run is late
-- (decision 0071).
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('ct-governor-eo', 'ocd-jurisdiction/country:us/state:ct/government', interval '2 days', false),
  ('hi-governor-eo', 'ocd-jurisdiction/country:us/state:hi/government', interval '2 days', false)
on conflict (adapter, jurisdiction_id) do nothing;
