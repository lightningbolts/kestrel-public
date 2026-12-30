-- Alembic revision k122_co_freshness: the Colorado fast adapter (K-122, decision 0257).
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('co-leg', 'ocd-jurisdiction/country:us/state:co/government', interval '5 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
