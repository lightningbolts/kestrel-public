-- Alembic revision k109_ca_leginfo: California's daily adapter (K-109, decision 0160; see the
-- .py file). Two new tables and one freshness target row: no lock on an existing table.

-- One California bill's pubinfo rows (BILL_TBL, its history, versions, authors, roll calls,
-- member votes and hearings), as the latest zip left them. Only the ca-leginfo runner writes it.
create table ingest.ca_pubinfo_bills (
  bill_id text primary key,                      -- pubinfo BILL_ID: '202520260SB16'
  session_year text not null,                    -- '20252026'
  doc jsonb not null,
  updated_at timestamptz not null default now()
);

-- The pubinfo lookup rows the bills point at: motions, committees and floors, hearing agendas.
create table ingest.ca_pubinfo_codes (
  kind text not null check (kind in ('motion', 'location', 'agenda')),
  code text not null,                            -- '147775', '20252026/CS61', 'CS61/2025-05-12'
  value jsonb not null,
  primary key (kind, code)
);

-- The same grants as schema.sql's "on all tables in schema ingest", so the schema drift check
-- sees identical ACLs.
revoke all on ingest.ca_pubinfo_bills, ingest.ca_pubinfo_codes from kestrel_ingest, kestrel_normalizer;
grant select, insert, update on ingest.ca_pubinfo_bills, ingest.ca_pubinfo_codes
  to kestrel_ingest, kestrel_normalizer;

-- The nightly incremental zip is read the next morning.
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('ca-leginfo', 'ocd-jurisdiction/country:us/state:ca/government', interval '1 day', true)
on conflict (adapter, jurisdiction_id) do nothing;
