-- Alembic revision k139_me_fast: the Maine fast adapter's freshness target (K-139, decision 0171).
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('me-legislature', 'ocd-jurisdiction/country:us/state:me/government', interval '5 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
