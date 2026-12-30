-- Alembic revision k152_ok_okhouse: Oklahoma House floor votes (K-152, decision 0178).
-- The vote list on former.okhouse.gov is polled every 5 minutes in session.
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('ok-okhouse', 'ocd-jurisdiction/country:us/state:ok/government', interval '5 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
