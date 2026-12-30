-- Alembic revision k294_bill_events_run: core.bill_events by run (K-294, decision 0373). The hourly
-- dashboard and voting-record jobs ask whether a live run recorded an event, once per run since a
-- scope's last count. The table is small (15 MB on 2026-11-29), and the normalizer writes it, so
-- the build waits for its lock with room to spare (decision 0063).
set local lock_timeout = '15min';
set local statement_timeout = '20min';
create index bill_events_run on core.bill_events (run_id);
