-- Alembic revision k833_live_read_idx (K-833, decision 0754).
-- latestRead (apps/web/lib/data/public.ts) reads, for each legislature feed, its newest finished
-- live read of one legislature, then keeps the newest of those: one entry of this index per feed.
-- Without it a legislature none of whose feeds has a matching run (Rhode Island) walked every run
-- by runs_finished, 273,000 rows, and passed the 2 s statement timeout under load. The build holds
-- a share lock on ingest.runs, which ingest writes, so it waits for the lock (decision 0063).
set local lock_timeout = '15min';
set local statement_timeout = '30min';

create index runs_live_read on ingest.runs (adapter, jurisdiction_id, finished_at desc)
  where kind = 'live' and status in ('succeeded', 'partial') and finished_at is not null;
