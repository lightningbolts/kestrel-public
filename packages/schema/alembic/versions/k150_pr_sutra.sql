-- Alembic revision k150_pr_sutra: Puerto Rico's SUTRA fast adapter (K-150).
-- SUTRA's event-date list is polled every 5 minutes, and each listed measure is read again
-- within 10 minutes, so an event SUTRA posts with today's date is stored within 15 minutes.
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('pr-sutra', 'ocd-jurisdiction/country:us/territory:pr/government', interval '15 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
