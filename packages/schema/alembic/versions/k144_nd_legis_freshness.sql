-- Alembic revision k144_nd_legis_freshness: the North Dakota fast adapter (K-144, decision 0242).
-- bills.json and roll_call.json are polled by conditional GET at every 5-minute cron start in
-- session.
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('nd-legis', 'ocd-jurisdiction/country:us/state:nd/government', interval '5 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
