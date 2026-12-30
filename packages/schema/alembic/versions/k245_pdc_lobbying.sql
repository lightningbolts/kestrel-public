-- Alembic revision k245_pdc_lobbying: Washington PDC lobbying open data (K-245, decision 0329).
-- core.lobby_reports also holds the federal LD-2 reports (K-246, jurisdiction 'us'), whose writer
-- names only the table's original columns. So the PDC-only columns, content_hash, and source_url
-- are nullable, and changed_at defaults to now(). Every PDC row sets all of them.
set local lock_timeout = '15min';
set local statement_timeout = '20min';

-- One row per L-2 report period, lobbyist (firm), and funding source. An amended report
-- replaces the values in place under the same source_key. changed_at moves only when
-- content_hash changes (rule 4).
alter table core.lobby_reports
  add column filer_pdc_id text,                         -- the lobbyist or firm's PDC id
  add column registration_id bigint,                    -- the L-1 registration named; null for own funds
  add column employer_pdc_id text,                      -- that registration's employer, once loaded
  add column own_funds boolean not null default false,  -- the source is the lobbyist's own funds
  add column report_id bigint,                          -- the current PDC report number
  add column sub_lobbyist_payments numeric(14, 2),
  add column issues text[] not null default '{}',       -- the issues lobbied, as written
  add column bill_numbers integer[] not null default '{}', -- base numbers named on the report
  add column bills_as_written text[] not null default '{}', -- 'SB5796', '5083, 1686', as written
  add column lobbied text[] not null default '{}',      -- who was lobbied, as written
  add column source_url text,                           -- the report page; every PDC row has one
  add column content_hash bytea,                        -- every PDC row sets it (rule 4)
  add column first_seen_at timestamptz not null default now(),
  add column changed_at timestamptz not null default now(),
  add column removed_at timestamptz;                    -- the report no longer names this source
create index lobby_reports_filer_period on core.lobby_reports (filer_pdc_id, period_start);
create index lobby_reports_report on core.lobby_reports (report_id);

-- Lobbyist employment registrations (PDC L-1): which lobbyist or firm works for which employer
-- in a year. Firms and employers only; individual agents are not stored.
create table core.lobby_employments (
  source_key text primary key,                   -- the PDC row id: '1074361-2028'
  jurisdiction_id text not null references core.jurisdictions,
  registration_id bigint not null,               -- the L-1 report number, which L-2 reports name
  lobbyist_pdc_id text not null,
  lobbyist_name text not null,                   -- a registered lobbyist or firm, published by the PDC
  employer_pdc_id text not null,
  employer_name_raw text not null,
  org_id uuid references core.orgs,
  contractor_pdc_id text,                        -- the firm that subcontracted this lobbyist
  contractor_name text,
  year smallint not null,
  months smallint[] not null default '{}',       -- the months registered, less exempt months
  source_url text,
  content_hash bytea not null,
  first_seen_at timestamptz not null default now(),
  changed_at timestamptz not null,
  raw_object_id bigint references ingest.raw_objects,
  last_run_id bigint references ingest.runs
);
create index lobby_employments_org on core.lobby_employments (org_id, year);
create index lobby_employments_lobbyist on core.lobby_employments (lobbyist_pdc_id, year);
create index lobby_employments_registration on core.lobby_employments (registration_id);

-- An employer's annual L-3 report totals: compensation paid and the expense lines, by year.
create table core.lobby_employer_years (
  source_key text primary key,                   -- the PDC row id: '17051-2028'
  jurisdiction_id text not null references core.jurisdictions,
  employer_pdc_id text not null,
  employer_name_raw text not null,
  org_id uuid references core.orgs,
  year smallint not null,
  compensation numeric(14, 2),
  total_expenses numeric(14, 2),
  amounts jsonb not null,                        -- every L-3 money column, as published
  source_url text,
  content_hash bytea not null,
  first_seen_at timestamptz not null default now(),
  changed_at timestamptz not null,
  raw_object_id bigint references ingest.raw_objects,
  last_run_id bigint references ingest.runs
);
create index lobby_employer_years_org on core.lobby_employer_years (org_id, year);

-- The same grants as schema.sql's "on all tables in schema core", in the same order, so the
-- schema drift check sees identical ACLs (default privileges would list them in another order).
revoke all on core.lobby_employments, core.lobby_employer_years
  from kestrel_normalizer, kestrel_ingest, kestrel_ml, kestrel_web;
grant select, insert, update, delete on core.lobby_employments, core.lobby_employer_years
  to kestrel_normalizer;
grant select on core.lobby_employments, core.lobby_employer_years
  to kestrel_ingest, kestrel_ml, kestrel_web;
