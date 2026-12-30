-- Alembic revision k762_poll_targets (K-762; see the .py file and decision 0726).

-- The first batch of sub-minute pollers: the House and Senate floor runners, the House schedule
-- and committee runner, and New Jersey's bill runner. Their 15-second probes give the speed; the
-- target is only the health check's staleness bound, 15 minutes, three times the 5-minute safety
-- sweep (as decision 0366 did for Idaho). Each adds a row if it is missing and keeps its
-- `in_session_only`; an existing row's target moves to 15 minutes.
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('us-house-floor', 'ocd-jurisdiction/country:us/government', interval '15 minutes', true),
  ('us-senate-floor', 'ocd-jurisdiction/country:us/government', interval '15 minutes', true),
  ('us-schedules', 'ocd-jurisdiction/country:us/government', interval '15 minutes', true),
  ('nj-njleg-bills', 'ocd-jurisdiction/country:us/state:nj/government', interval '15 minutes', true)
on conflict (adapter, jurisdiction_id) do update set target = excluded.target;
