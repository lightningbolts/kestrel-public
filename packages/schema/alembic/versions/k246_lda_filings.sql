-- Alembic revision k246_lda_filings: federal Lobbying Disclosure Act filings (K-246, decision 0324).
-- LD-1 registrations and LD-2 quarterly reports from the Senate Office of Public Records' LDA.gov
-- REST API (anonymous, 15 requests a minute). Each LD-2 also writes one core.lobby_reports row
-- (jurisdiction 'us') and core.lobby_bill_links rows (via 'report') for the bills it names, so
-- federal lobbying shows next to bills the same way Washington's PDC reports do.

create table core.lda_issue_codes (
  code text primary key,                         -- 'ENV', the LDA general issue area code
  label text not null                            -- 'Environment/Superfund'
);

create table core.lda_registrants (
  id bigint primary key,                         -- the LDA registrant id
  house_registrant_id integer,
  name text not null,
  org_id uuid references core.orgs,              -- matched by normalized name
  state text,
  country text,
  content_hash bytea not null,
  changed_at timestamptz not null default now(),
  last_run_id bigint references ingest.runs
);
create index lda_registrants_org on core.lda_registrants (org_id);

create table core.lda_clients (
  id bigint primary key,                         -- the LDA client id: one registrant's client
  registrant_id bigint not null references core.lda_registrants,
  name text not null,
  org_id uuid references core.orgs,              -- matched by normalized name
  description text,
  state text,
  country text,
  government_entity boolean,
  self_select boolean,                           -- the registrant lobbies for itself
  effective_on date,
  content_hash bytea not null,
  changed_at timestamptz not null default now(),
  last_run_id bigint references ingest.runs
);
create index lda_clients_org on core.lda_clients (org_id);
create index lda_clients_registrant on core.lda_clients (registrant_id);

-- Registered lobbyists are named on the public filing (2 U.S.C. 1603, 1604). Not testimony: rule
-- 11 does not apply.
create table core.lda_lobbyists (
  id bigint primary key,                         -- the LDA lobbyist id
  name text not null,                            -- 'Ryan Shay'
  first_name text,
  middle_name text,
  last_name text not null,
  suffix text,
  content_hash bytea not null,
  changed_at timestamptz not null default now(),
  last_run_id bigint references ingest.runs
);

create table core.lda_filings (
  filing_uuid uuid primary key,
  filing_type text not null,                     -- 'RR', 'Q1', '2A', '3T', 'Q4Y', ...
  kind text not null check (kind in ('registration', 'report', 'termination')),
  amendment boolean not null,
  no_activity boolean not null,
  filing_year smallint not null,
  filing_period text not null check (filing_period in (
    'first_quarter', 'second_quarter', 'third_quarter', 'fourth_quarter', 'mid_year', 'year_end')),
  period_start date not null,
  period_end date not null,
  registrant_id bigint not null references core.lda_registrants,
  client_id bigint not null references core.lda_clients,
  income numeric(14, 2),
  expenses numeric(14, 2),
  expenses_method text,
  posted_at timestamptz not null,                -- when LDA.gov posted the filing
  termination_on date,
  document_url text not null,
  report_id uuid references core.lobby_reports on delete set null,
  content_hash bytea not null,
  changed_at timestamptz not null default now(),
  raw_object_id bigint references ingest.raw_objects,
  last_run_id bigint references ingest.runs
);
create index lda_filings_report on core.lda_filings (registrant_id, client_id, filing_year, filing_period);
create index lda_filings_posted on core.lda_filings (posted_at);

create table core.lda_activities (
  filing_uuid uuid not null references core.lda_filings on delete cascade,
  ordinal smallint not null,                     -- the activity's place on the filing, from 1
  issue_code text not null,
  description text not null default '',
  foreign_entity_issues text,
  government_entities text[] not null default '{}',
  primary key (filing_uuid, ordinal)
);
create index lda_activities_issue on core.lda_activities (issue_code);

create table core.lda_activity_lobbyists (
  filing_uuid uuid not null,
  ordinal smallint not null,
  lobbyist_id bigint not null references core.lda_lobbyists,
  covered_position text,                         -- the past government job the filing discloses
  is_new boolean not null default false,
  primary key (filing_uuid, ordinal, lobbyist_id),
  foreign key (filing_uuid, ordinal) references core.lda_activities on delete cascade
);
create index lda_activity_lobbyists_lobbyist on core.lda_activity_lobbyists (lobbyist_id);

-- A bill an activity names ('H.R. 1234'), in the Congress of the filing year. bill_id is null
-- until the bill is stored; the job retries unlinked mentions each run.
create table core.lda_bill_mentions (
  filing_uuid uuid not null,
  ordinal smallint not null,
  congress smallint not null,
  bill_type text not null,                       -- 'HR', 'S', 'HRES', ... (congress/identity.py)
  base_number integer not null,
  mention text not null,                         -- as written: 'H.R.1234'
  bill_id uuid references core.bills on delete set null,
  primary key (filing_uuid, ordinal, congress, bill_type, base_number),
  foreign key (filing_uuid, ordinal) references core.lda_activities on delete cascade
);
create index lda_bill_mentions_bill on core.lda_bill_mentions (bill_id);
create index lda_bill_mentions_unlinked on core.lda_bill_mentions (congress, bill_type, base_number)
  where bill_id is null;

-- The same grants as schema.sql's "on all tables in schema core", in the same order, so the
-- schema drift check sees identical ACLs (default privileges would list them in another order).
revoke all on core.lda_issue_codes, core.lda_registrants, core.lda_clients, core.lda_lobbyists, core.lda_filings, core.lda_activities, core.lda_activity_lobbyists, core.lda_bill_mentions from kestrel_normalizer, kestrel_ingest, kestrel_ml, kestrel_web;
grant select, insert, update, delete on core.lda_issue_codes, core.lda_registrants, core.lda_clients, core.lda_lobbyists, core.lda_filings, core.lda_activities, core.lda_activity_lobbyists, core.lda_bill_mentions to kestrel_normalizer;
grant select on core.lda_issue_codes, core.lda_registrants, core.lda_clients, core.lda_lobbyists, core.lda_filings, core.lda_activities, core.lda_activity_lobbyists, core.lda_bill_mentions to kestrel_ingest, kestrel_ml, kestrel_web;
