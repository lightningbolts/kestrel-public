-- Alembic revision k125_ky_lrc: the Kentucky Legislative Record (K-125, decision 0238).
-- The proceedings pages are polled every 15 minutes in session.
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('ky-lrc', 'ocd-jurisdiction/country:us/state:ky/government', interval '15 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
