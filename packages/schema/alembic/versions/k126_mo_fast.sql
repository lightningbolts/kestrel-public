-- Alembic revision k126_mo_fast: the Missouri fast adapter (K-126, decision 0255).
-- The Senate's daily action list is polled every 2 minutes in session.
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('mo-legislature', 'ocd-jurisdiction/country:us/state:mo/government', interval '5 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
