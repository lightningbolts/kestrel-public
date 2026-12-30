-- Alembic revision k155_id_freshness: the Idaho fast adapter (K-155, decision 0245). The status
-- list page is read at every 15-minute cron start in session.
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('id-legislature', 'ocd-jurisdiction/country:us/state:id/government', interval '15 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
