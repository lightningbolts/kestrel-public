-- Alembic revision k516_hearing_sources: the West Virginia and DC hearings adapters (K-516,
-- decision 0566). Both write hearings only; Open States owns their bills. Cron starts each every
-- 15 minutes in session and every 30 between sessions.
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('wv-wvlegis', 'ocd-jurisdiction/country:us/state:wv/government', interval '15 minutes', true),
  ('dc-council', 'ocd-jurisdiction/country:us/district:dc/government', interval '15 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
