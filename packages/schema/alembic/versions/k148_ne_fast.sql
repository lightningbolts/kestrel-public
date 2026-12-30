-- Alembic revision k148_ne_fast: the Nebraska Legislature fast adapter (K-148, decision 0261).
-- The agenda's bills are read every few minutes in session; target 15 minutes.
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('ne-legislature', 'ocd-jurisdiction/country:us/state:ne/government', interval '15 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
