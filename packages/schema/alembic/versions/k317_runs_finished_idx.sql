-- Alembic revision k317_runs_finished_idx (K-317, decision 0390).
-- The normalizer writes core.bills and every job writes ingest.runs all the time. Wait out their
-- transactions, and leave time for the wait plus two index builds (decision 0063).
set local lock_timeout = '15min';
set local statement_timeout = '30min';
-- The bill list's source line: each adapter's latest succeeded run, one index probe an adapter
-- instead of a scan of every succeeded run.
create index runs_succeeded_finished on ingest.runs (adapter, finished_at desc)
  where status = 'succeeded';
-- The bill list's chamber filter: the bills that began in the chambers of one kind, counted from
-- this index alone instead of from every bill.
create index bills_origin_chamber on core.bills (origin_chamber_id) where removed_at is null;
