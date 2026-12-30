-- Alembic revision k135_nv_nelis: the Nevada fast adapter (K-135, decision 0184).
-- NELIS has no change list, so the runner walks every bill's overview: 1 hour in session.
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('nv-nelis', 'ocd-jurisdiction/country:us/state:nv/government', interval '1 hour', true)
on conflict (adapter, jurisdiction_id) do nothing;
