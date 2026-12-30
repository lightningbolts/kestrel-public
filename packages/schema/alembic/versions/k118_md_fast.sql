-- Alembic revision k118_md_fast: the Maryland fast adapter (K-118, decision 0254).
-- Floor actions in 5 minutes in session; other actions follow the master list within 1 hour.
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('md-mgaleg', 'ocd-jurisdiction/country:us/state:md/government', interval '5 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
