-- Alembic revision k120_al_freshness: the Alabama fast adapter (K-120, decision 0236).
-- The ALISON change list is polled every 2 minutes in session.
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('al-alison', 'ocd-jurisdiction/country:us/state:al/government', interval '5 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
