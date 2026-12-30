-- Alembic revision k131_ia_legis: the Iowa fast adapter's freshness target (K-131, decision 0162).
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('ia-legis', 'ocd-jurisdiction/country:us/state:ia/government', interval '5 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
