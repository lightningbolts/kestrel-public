-- Alembic revision k156_vt_milestones: Vermont milestones (K-156, decision 0246).
-- The Bills Passed lists are read at every cron start in session (every 10 minutes).
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('vt-legislature-milestones', 'ocd-jurisdiction/country:us/state:vt/government', interval '30 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
