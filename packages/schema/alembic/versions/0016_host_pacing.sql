-- The next free request slot for each host, shared by every machine that fetches (decision 0078).
create table ingest.host_pacing (
  host text primary key,
  next_at timestamptz not null
);

-- The same grants as schema.sql's "on all tables in schema ingest", so the schema drift check
-- sees identical ACLs.
revoke all on ingest.host_pacing from kestrel_ingest, kestrel_normalizer;
grant select, insert, update on ingest.host_pacing to kestrel_ingest, kestrel_normalizer;
