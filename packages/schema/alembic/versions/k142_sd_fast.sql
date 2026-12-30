-- Alembic revision k142_sd_fast: the South Dakota fast adapter (K-142, decision 0149).
-- BillStatus is polled every 5 minutes in session.
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('sd-legislature', 'ocd-jurisdiction/country:us/state:sd/government', interval '5 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
