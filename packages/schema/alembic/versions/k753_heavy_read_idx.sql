-- Alembic revision k753_heavy_read_idx (K-753; see the .py file and decision 0716).

set local lock_timeout = '15min';
set local statement_timeout = '30min';

-- ml dashboards/panels.py: the adapters that wrote a session's roll calls, from the index alone.
create index votes_session_kind_run on core.votes (session_id, record_kind) include (last_run_id);

-- text/backfill.py: open fetch_text jobs a host, for the backlog's per-host cap.
create index jobs_open_text_host on ingest.jobs (host)
  where kind = 'fetch_text' and status in ('pending', 'running') and host is not null;
