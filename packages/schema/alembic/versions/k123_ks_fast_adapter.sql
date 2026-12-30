-- Alembic revision k123_ks_fast_adapter: the Kansas fast adapter (K-123, decision 0166).
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('ks-kslegislature', 'ocd-jurisdiction/country:us/state:ks/government', interval '5 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
