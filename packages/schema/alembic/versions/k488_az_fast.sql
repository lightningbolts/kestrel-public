-- Alembic revision k488_az_fast: the Arizona fast adapter (K-488, decision 0540).
-- The legservice SOAP service's BillsUpdated list, every 5 minutes in session.
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('az-legservice', 'ocd-jurisdiction/country:us/state:az/government', interval '15 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
