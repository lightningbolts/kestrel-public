-- Alembic revision k141_mt_legmt: the Montana fast adapter (K-141, decision 0241).
-- api.legmt.gov is polled every 5 minutes in session at its 10-second Crawl-delay.
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('mt-legmt', 'ocd-jurisdiction/country:us/state:mt/government', interval '15 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
