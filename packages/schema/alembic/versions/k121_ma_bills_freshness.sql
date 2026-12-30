-- Alembic revision k121_ma_bills_freshness: the Massachusetts bill action runner's freshness
-- target (K-121, decision 0237; see the .py file).
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('ma-malegislature-bills', 'ocd-jurisdiction/country:us/state:ma/government', interval '5 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
