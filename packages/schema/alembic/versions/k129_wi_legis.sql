-- Alembic revision k129_wi_legis: the Wisconsin fast adapter's freshness target (K-129, decision 0164).
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('wi-legis', 'ocd-jurisdiction/country:us/state:wi/government', interval '5 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
