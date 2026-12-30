-- Alembic revision k134_la_legis: the Louisiana fast adapter's freshness target (K-134, decision 0191).
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('la-legis', 'ocd-jurisdiction/country:us/state:la/government', interval '1 hour', true)
on conflict (adapter, jurisdiction_id) do nothing;
