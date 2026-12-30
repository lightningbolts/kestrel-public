-- Alembic revision k138_nh_gencourt: the New Hampshire fast adapter (K-138, decision 0189).
-- The General Court's dump is polled every 3 minutes in session: actions and roll call totals
-- within 5 minutes.
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('nh-gencourt', 'ocd-jurisdiction/country:us/state:nh/government', interval '5 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
