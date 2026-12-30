-- Alembic revision k116_va_lis: the Virginia LIS fast adapter (K-116, decision 0233).
-- The hub pushes each history event; the runner commits the bill within a minute.
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('va-lis', 'ocd-jurisdiction/country:us/state:va/government', interval '5 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
