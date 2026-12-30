-- Alembic revision k140_ar_bills_freshness: the Arkansas bill action runner's freshness target
-- (K-140, decision 0258; see the .py file).
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('ar-arkleg-bills', 'ocd-jurisdiction/country:us/state:ar/government', interval '15 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
