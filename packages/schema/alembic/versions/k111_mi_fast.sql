-- Alembic revision k111_mi_fast: the Michigan fast adapter (K-111, decision 0161).
-- billupdate.xml is polled every 2 minutes in session; each changed bill costs four
-- LITWebServices calls at one request per second.
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('mi-legislature', 'ocd-jurisdiction/country:us/state:mi/government', interval '5 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
