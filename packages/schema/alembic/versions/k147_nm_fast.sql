-- Alembic revision k147_nm_fast: the New Mexico fast adapter (K-147, decision 0382). The
-- Legislation Listing is posted at every 15-minute cron start in session.
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('nm-nmlegis', 'ocd-jurisdiction/country:us/state:nm/government', interval '30 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
