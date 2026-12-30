
-- K-870, decision 0778. One first observation per feed item; failures have no fingerprint.
create table ingest.latency_probes (
  id uuid primary key default gen_random_uuid(),
  jurisdiction_id text not null,
  adapter text not null,
  source_url text not null,
  feed text not null,
  raw_object_id bigint references ingest.raw_objects,
  fingerprint text,
  status text not null check (status in ('baseline', 'seen', 'failed')),
  checked_at timestamptz not null,
  source_posted_at timestamptz,
  source_reported_at timestamptz,
  occurred_at timestamptz,
  check ((status = 'seen') = (source_posted_at is not null)),
  check ((status = 'failed') = (fingerprint is null)),
  unique (jurisdiction_id, adapter, feed, fingerprint)
);
create index latency_probe_match on ingest.latency_probes (jurisdiction_id, adapter, fingerprint);

create table ingest.latency_samples (
  sample_key text primary key,
  jurisdiction_id text not null,
  adapter text not null,
  event_type text not null,
  event_id bigint unique,
  bill_id uuid not null,
  probe_id uuid references ingest.latency_probes,
  raw_object_id bigint references ingest.raw_objects,
  occurred_on date,
  occurred_at timestamptz,
  ground_truth boolean not null default false,
  source_reported_at timestamptz,
  source_posted_at timestamptz,
  fetched_at timestamptz,
  detected_at timestamptz not null,
  queued_at timestamptz,
  delivered_at timestamptz
);
create index latency_window on ingest.latency_samples (detected_at, event_type);

create table ingest.latency_benchmark_runs (
  id uuid primary key default gen_random_uuid(),
  created_at timestamptz not null default now(),
  since timestamptz,
  until timestamptz not null,
  event_type text,
  summary jsonb not null
);
grant select, insert, update on ingest.latency_probes, ingest.latency_samples,
  ingest.latency_benchmark_runs to kestrel_ingest, kestrel_normalizer;
grant select on ingest.latency_benchmark_runs to kestrel_web;
