-- Alembic revision k112_nc_fast: the North Carolina fast adapter (K-112, decision 0159).
-- The chamber action feeds are read every 2 minutes in session; a changed bill follows in the
-- same run.
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('nc-ncleg', 'ocd-jurisdiction/country:us/state:nc/government', interval '5 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
