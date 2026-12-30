-- Alembic revision k127_in_fast: the Indiana fast adapter (K-127, decision 0163).
-- Every bill is re-read within an hour in session; the IGA API has no confirmed change list.
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('in-iga', 'ocd-jurisdiction/country:us/state:in/government', interval '1 hour', true)
on conflict (adapter, jurisdiction_id) do nothing;
