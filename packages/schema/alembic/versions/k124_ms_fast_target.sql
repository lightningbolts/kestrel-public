-- Alembic revision k124_ms_fast_target: the Mississippi fast adapter (K-124, decision 0165).
-- The bill status change list is polled every 2 minutes in session.
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('ms-billstatus', 'ocd-jurisdiction/country:us/state:ms/government', interval '5 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
