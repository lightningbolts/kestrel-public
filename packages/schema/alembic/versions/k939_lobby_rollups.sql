-- Alembic revision k939_lobby_rollups (K-939, decision 0840).

-- Lobbying rollups for the public lobbying pages. Only the normalizer writes them
-- (kestrel_ingest.lobbying.rollups, after each PDC and LDA load), so no page adds up
-- lobby_reports or lda_filings when a reader opens it (rule 25). Each run computes every row in
-- temp tables and writes only the rows that differ. Federal and Washington money are never added
-- together: each row belongs to one jurisdiction, and a period is a federal quarter or a
-- Washington calendar year.
--
-- No foreign keys (decision 0686): the tables are derived and rebuilt from their sources, a key's
-- check would hold key-share locks on core.orgs and core.bills rows until the rollup commits and
-- could block the loaders, and the pages join core.orgs and core.bills, so a row for a removed
-- org or bill shows nothing and leaves at the next run.

-- One organization's lobbying in one jurisdiction and period. An org merged into another
-- (core.orgs.merged_into) is counted under the org it was merged into.
create table core.lobby_org_periods (
  org_id uuid not null,
  jurisdiction_id text not null,
  period_start date not null,                    -- a federal quarter, or a Washington year
  period_end date not null,
  name text not null,
  spend numeric(14, 2),                          -- each dollar once (decision 0840); null when none was reported
  basis text not null check (basis in ('lda-expenses', 'lda-income', 'pdc-l2')),
  income numeric(14, 2),                         -- federal: outside firms' income; Washington: lobbyists' compensation
  expenses numeric(14, 2),                       -- federal: its own LD-2 expenses; Washington: lobbyists' expenses
  employer_total numeric(14, 2),                 -- Washington: the employer's own L-3 total, shown beside, never added
  reports integer not null,
  filers integer not null,                       -- lobbyists or firms that reported for it
  bills integer not null,
  issues text[] not null default '{}',           -- LDA issue codes, or PDC subjects as written
  filer_list jsonb not null default '[]',        -- [{key, name, amount, sub, self}]
  primary key (org_id, jurisdiction_id, period_start)
);
create index lobby_org_periods_rank on core.lobby_org_periods
  (jurisdiction_id, period_start, spend desc nulls last, org_id);
create index lobby_org_periods_name on core.lobby_org_periods using gin (name gin_trgm_ops);
create index lobby_org_periods_issues on core.lobby_org_periods using gin (issues);

-- One row per organization with any lobbying report: what its page shows besides the periods.
create table core.lobby_org_summaries (
  org_id uuid primary key,
  name text not null,
  jurisdictions text[] not null,
  first_period date not null,
  last_period date not null,
  reports integer not null,
  bill_count integer not null,
  bill_counts jsonb not null default '{}',       -- bills per jurisdiction: {"us": 3, "wa": 25}
  issues jsonb not null default '[]',            -- [{j, code, label, reports}]
  agencies jsonb not null default '[]',          -- [{j, name, reports}]
  positions jsonb not null default '[]',         -- federal covered positions: [{key, name, position, last}]
  filings jsonb not null default '[]'            -- the newest filings: [{j, start, end, filer, key, amount, url, form, read}]
);
create index lobby_org_summaries_name on core.lobby_org_summaries using gin (name gin_trgm_ops);

-- A bill an organization's reports name, with the filings that name it. Serves the bill page's
-- Lobbying section (by bill) and the organization page's bills (by org).
create table core.lobby_org_bills (
  org_id uuid not null,
  bill_id uuid not null,
  jurisdiction_id text not null,
  first_period date not null,
  last_period date not null,
  last_period_end date not null,
  periods integer not null,
  filing_count integer not null,
  filings jsonb not null default '[]',           -- every filing, newest first: [{start, end, filer, key, url}]
  primary key (org_id, bill_id)
);
create index lobby_org_bills_bill on core.lobby_org_bills (bill_id, last_period desc, org_id);
create index lobby_org_bills_org on core.lobby_org_bills (org_id, last_period desc, bill_id);

-- One lobbyist or firm in one period. filer_key is the page address (decision 0840):
-- 'pdc-<PDC filer id>', 'lda-registrant-<LDA registrant id>', 'lda-lobbyist-<LDA lobbyist id>'.
create table core.lobby_filer_periods (
  filer_key text not null,
  jurisdiction_id text not null,
  period_start date not null,
  period_end date not null,
  name text not null,
  clients integer not null,
  compensation numeric(14, 2),                   -- PDC compensation, or LDA income; null for an LDA lobbyist
  expenses numeric(14, 2),
  reports integer not null,
  bills integer not null,
  client_list jsonb not null default '[]',       -- [{orgId, name, amount, expenses, sub, own, via, viaKey}]
  primary key (filer_key, period_start)
);
create index lobby_filer_periods_rank on core.lobby_filer_periods
  (jurisdiction_id, period_start, compensation desc nulls last, filer_key);
create index lobby_filer_periods_name on core.lobby_filer_periods using gin (name gin_trgm_ops);

create table core.lobby_filer_summaries (
  filer_key text primary key,
  jurisdiction_id text not null,
  name text not null,
  first_period date not null,
  last_period date not null,
  reports integer not null,
  bill_count integer not null,
  bills jsonb not null default '[]',             -- [{billId, last, reports}], newest first
  issues jsonb not null default '[]',            -- [{code, label, reports}]
  positions jsonb not null default '[]'          -- an LDA lobbyist's covered positions, as filed
);
create index lobby_filer_summaries_name on core.lobby_filer_summaries using gin (name gin_trgm_ops);

-- One jurisdiction's totals in one period, the issues lobbied most, and what changed.
create table core.lobby_jurisdiction_periods (
  jurisdiction_id text not null,
  period_start date not null,
  period_end date not null,
  spend numeric(16, 2),
  reports integer not null,
  orgs integer not null,
  filers integer not null,
  bills integer not null,
  issues jsonb not null default '[]',            -- [{code, label, reports}]
  changes jsonb not null default '{}',           -- {basis, through, rows: [{orgId, name, now, before}]}
  primary key (jurisdiction_id, period_start)
);

-- Each source's newest finished run, written by every rollup call even when nothing else changed,
-- so the pages' as-of times never wait on a change to the reports. Whether a period is past its
-- filing deadline is worked out from its end date when a page reads it, never stored.
create table core.lobby_sources (
  jurisdiction_id text primary key,
  adapter text not null,                         -- 'us-lda', 'wa-pdc'
  read_at timestamptz
);

-- The organization page follows merges down to every org merged into it (testimony as any of
-- them), one indexed step at a time.
set local lock_timeout = '10s';
create index orgs_merged_into on core.orgs (merged_into) where merged_into is not null;

-- The same grants as schema.sql's "on all tables in schema core", in the same order, so the
-- schema drift check sees identical ACLs (default privileges would list them in another order).
revoke all on core.lobby_org_periods, core.lobby_org_summaries, core.lobby_org_bills, core.lobby_filer_periods, core.lobby_filer_summaries, core.lobby_jurisdiction_periods, core.lobby_sources from kestrel_normalizer, kestrel_ingest, kestrel_ml, kestrel_web;
grant select, insert, update, delete on core.lobby_org_periods, core.lobby_org_summaries, core.lobby_org_bills, core.lobby_filer_periods, core.lobby_filer_summaries, core.lobby_jurisdiction_periods, core.lobby_sources to kestrel_normalizer;
grant select on core.lobby_org_periods, core.lobby_org_summaries, core.lobby_org_bills, core.lobby_filer_periods, core.lobby_filer_summaries, core.lobby_jurisdiction_periods, core.lobby_sources to kestrel_ingest, kestrel_ml, kestrel_web;
