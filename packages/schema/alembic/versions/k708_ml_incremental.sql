-- Alembic revision k708_ml_incremental (K-708; see the .py file).

-- ingest.runs is small (one row per run), so the index builds in seconds, but a plain create index
-- waits for every open transaction that wrote a run and holds back each writer queued behind it.
-- Give up after 10 s instead of queueing the ingest jobs (decisions 0063 and 0686); CI retries the
-- deploy. ml.member_vote_refreshes has one row per legislature and only kestrel_ml writes it.
set local lock_timeout = '10s';
set local statement_timeout = '5min';

-- The runs that finished since a time, and the ones still going (finished_at null), for the ML
-- jobs' one read of what changed per run (decision 0689).
create index runs_finished on ingest.runs (finished_at);

-- When the job last counted every session of the legislature. Between those daily counts it
-- recounts only the sessions whose bills recorded events (decision 0689); null counts all.
alter table ml.member_vote_refreshes add column full_at timestamptz;
