-- Alembic revision k107_ny_fast: the New York fast adapter (K-107, decision 0207).
-- The Open Legislation update feed is polled every 2 minutes in session.
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('ny-nysenate', 'ocd-jurisdiction/country:us/state:ny/government', interval '5 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
