-- K-874: partial index for /health latest overall latency benchmark lookup.
create index latency_benchmark_runs_overall
  on ingest.latency_benchmark_runs (created_at desc)
  where event_type is null;
