-- Alembic revision k151_senate_floor: the Senate LIS floor activity file (K-151, decision 0244).
-- LIS posts each legislative day's file the next morning; the runner reads it every 15 minutes.
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('us-senate-floor', 'ocd-jurisdiction/country:us/government', interval '1 day', true)
on conflict (adapter, jurisdiction_id) do nothing;
