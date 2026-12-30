-- Alembic revision k113_us_schedules: the House floor schedule and committee meetings (K-113,
-- decision 0253). Bills This Week is read every 5 minutes, the Senate list every 5 minutes, and
-- the House committee feeds every 15 minutes, so 15 minutes covers the slowest part.
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('us-schedules', 'ocd-jurisdiction/country:us/government', interval '15 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
