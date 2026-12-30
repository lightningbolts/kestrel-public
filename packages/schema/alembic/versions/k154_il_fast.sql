-- Alembic revision k154_il_fast: the Illinois fast adapter (K-154, decision 0188).
-- The Status of Bills report is polled every 15 minutes; changed bills are read at the
-- 10-second Crawl-delay, so the target is 2 hours in session.
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('il-ilga', 'ocd-jurisdiction/country:us/state:il/government', interval '2 hours', true)
on conflict (adapter, jurisdiction_id) do nothing;
