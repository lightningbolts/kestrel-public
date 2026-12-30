-- Alembic revision k110_tx_tlo: the Texas Legislature Online fast adapter (K-110, decision 0230).
-- The TLC rewrites its change list about hourly, so a change reaches Kestrel within 1 hour.
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('tx-tlo', 'ocd-jurisdiction/country:us/state:tx/government', interval '1 hour', true)
on conflict (adapter, jurisdiction_id) do nothing;
