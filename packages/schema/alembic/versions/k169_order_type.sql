-- Alembic revision k169_order_type: the order type and the first four state governor adapters
-- (K-169, docs/decisions/0596-governor-orders-batch-1.md).
set local lock_timeout = '15min';
set local statement_timeout = '20min';

alter table core.executive_orders
  add column order_type text not null default 'executive_order'
    check (order_type in ('executive_order', 'proclamation', 'memorandum',
                          'executive_directive', 'administrative_order'));

-- The four state lists are read once a day; two days without a good run is late (decision 0071).
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('ne-governor-eo', 'ocd-jurisdiction/country:us/state:ne/government', interval '2 days', false),
  ('nj-governor-eo', 'ocd-jurisdiction/country:us/state:nj/government', interval '2 days', false),
  ('mt-governor-eo', 'ocd-jurisdiction/country:us/state:mt/government', interval '2 days', false),
  ('sd-governor-eo', 'ocd-jurisdiction/country:us/state:sd/government', interval '2 days', false)
on conflict (adapter, jurisdiction_id) do nothing;
