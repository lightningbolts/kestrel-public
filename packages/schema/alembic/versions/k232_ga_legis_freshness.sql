-- Alembic revision k232_ga_legis_freshness: the Georgia fast adapter (K-115, decision 0309).
-- The runner reads the vote lists every 2 minutes and sweeps the search pages every 6.
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('ga-legis', 'ocd-jurisdiction/country:us/state:ga/government', interval '10 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
