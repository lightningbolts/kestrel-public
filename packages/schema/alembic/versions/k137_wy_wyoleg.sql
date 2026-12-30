-- Alembic revision k137_wy_wyoleg: the Wyoming fast adapter's freshness target (K-137, decision 0172).
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('wy-wyoleg', 'ocd-jurisdiction/country:us/state:wy/government', interval '5 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
