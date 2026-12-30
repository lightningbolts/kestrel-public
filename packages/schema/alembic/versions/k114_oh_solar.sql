-- Alembic revision k114_oh_solar: the Ohio fast adapter's freshness target (K-114, decision 0231).
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('oh-solar', 'ocd-jurisdiction/country:us/state:oh/government', interval '5 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
