-- Alembic revision 0001: core, ingest, ml, roles, grants.
-- Split verbatim from packages/schema/schema.sql sections 0 to 10 and the non-app grants in
-- section 16. The app schema's tables, row-level security, and grants are in the first Drizzle
-- migration (packages/schema/drizzle/0000_app_baseline.sql), which runs after this one.
-- CI builds a database from the migrations and compares it with schema.sql (make schema-drift).

-- Conventions
--   * Primary keys are uuid (v7, time-ordered) unless a table is a pure log, which uses bigint identity.
--   * Closed value sets are text with a CHECK constraint, not enum types, so a new value is a one-line migration.
--   * Legislative dates are `date` in the jurisdiction's own time zone. Only fetch, detection,
--     and user-action times are `timestamptz`.
--   * Every core row that came from a source carries raw_object_id and last_run_id.
--   * Rows a source stops publishing get removed_at, never a hard delete.
--   * Every app table carries workspace_id and has row-level security on.

------------------------------------------------------------------------------
-- 0. Extensions, schemas, roles, helpers
------------------------------------------------------------------------------

create extension if not exists pgcrypto;
create extension if not exists citext;
create extension if not exists pg_trgm;
create extension if not exists btree_gist;
create extension if not exists postgis;
create extension if not exists vector;
create schema if not exists partman;
create extension if not exists pg_partman schema partman;

create schema if not exists os;      -- Open States runner only (tables created by openstates-core)
create schema if not exists ingest;  -- ingestion workers
create schema if not exists core;    -- normalizer only
create schema if not exists app;     -- web app only
create schema if not exists ml;      -- ML and embedding jobs only

-- One login role per writer. Passwords are set by the host, never here.
do $$
begin
  if not exists (select from pg_roles where rolname = 'kestrel_scraper')    then create role kestrel_scraper login; end if;
  if not exists (select from pg_roles where rolname = 'kestrel_ingest')     then create role kestrel_ingest login; end if;
  if not exists (select from pg_roles where rolname = 'kestrel_normalizer') then create role kestrel_normalizer login; end if;
  if not exists (select from pg_roles where rolname = 'kestrel_ml')         then create role kestrel_ml login; end if;
  if not exists (select from pg_roles where rolname = 'kestrel_web')        then create role kestrel_web login; end if;
  if not exists (select from pg_roles where rolname = 'kestrel_billing')    then create role kestrel_billing login; end if;
end $$;

-- Time-ordered uuid (RFC 9562 version 7). Postgres 18 adds uuidv7(); this keeps v16 working.
create or replace function public.uuid_v7() returns uuid
language plpgsql volatile as $$
declare
  ts bigint := floor(extract(epoch from clock_timestamp()) * 1000);
  b bytea := gen_random_bytes(16);
begin
  b := set_byte(b, 0, ((ts >> 40) & 255)::int);
  b := set_byte(b, 1, ((ts >> 32) & 255)::int);
  b := set_byte(b, 2, ((ts >> 24) & 255)::int);
  b := set_byte(b, 3, ((ts >> 16) & 255)::int);
  b := set_byte(b, 4, ((ts >> 8) & 255)::int);
  b := set_byte(b, 5, (ts & 255)::int);
  b := set_byte(b, 6, (get_byte(b, 6) & 15) | 112);   -- version 7
  b := set_byte(b, 8, (get_byte(b, 8) & 63) | 128);   -- variant 10
  return encode(b, 'hex')::uuid;
end $$;

------------------------------------------------------------------------------
-- 1. ingest: runs, raw payloads, cursors, job queue
------------------------------------------------------------------------------

create table ingest.runs (
  id bigint generated always as identity primary key,
  adapter text not null,                         -- 'wa-wslws', 'openstates', 'govinfo-billstatus', 'us-votes', ...
  jurisdiction_id text,                          -- null for multi-jurisdiction runs
  kind text not null check (kind in ('live', 'backfill', 'replay')),
  status text not null default 'running' check (status in ('running', 'succeeded', 'failed', 'partial')),
  started_at timestamptz not null default now(),
  finished_at timestamptz,
  counts jsonb not null default '{}',            -- {"fetched": n, "parsed": n, "events": n, ...}
  errors jsonb not null default '[]',
  code_version text not null                     -- git sha of the worker
);
create index runs_adapter_started on ingest.runs (adapter, jurisdiction_id, started_at desc);

create table ingest.raw_objects (
  id bigint generated always as identity primary key,
  run_id bigint not null references ingest.runs,
  source text not null,
  url text not null,
  fetched_at timestamptz not null default now(),
  http_status smallint,
  media_type text,
  bytes bigint not null,
  sha256 bytea not null,
  object_key text not null                       -- R2 key; identical payloads share one object
);
create index raw_objects_sha on ingest.raw_objects (sha256);
create index raw_objects_url on ingest.raw_objects (url, fetched_at desc);

create table ingest.cursors (
  adapter text not null,
  jurisdiction_id text not null default '',
  cursor jsonb not null,
  updated_at timestamptz not null default now(),
  primary key (adapter, jurisdiction_id)
);

create table ingest.freshness_targets (
  adapter text not null,
  jurisdiction_id text not null default '',
  target interval not null,                      -- section 5 freshness table
  in_session_only boolean not null default true,
  primary key (adapter, jurisdiction_id)
);

-- Shared work queue. The normalizer and the web app (report jobs) may insert. Workers claim with
-- SELECT ... FOR UPDATE SKIP LOCKED.
create table ingest.jobs (
  id bigint generated always as identity primary key,
  kind text not null,                            -- 'fetch_text', 'summarize', 'match_event', 'render_report', ...
  payload jsonb not null,
  dedupe_key text,                               -- optional; one open job per key
  status text not null default 'pending' check (status in ('pending', 'running', 'done', 'failed', 'dead')),
  priority smallint not null default 5,          -- 1 = first
  run_after timestamptz not null default now(),
  attempts smallint not null default 0,
  max_attempts smallint not null default 6,
  locked_by text,
  locked_at timestamptz,
  last_error text,
  created_at timestamptz not null default now(),
  finished_at timestamptz
);
create index jobs_claim on ingest.jobs (priority, run_after) where status = 'pending';
create unique index jobs_open_dedupe on ingest.jobs (kind, dedupe_key)
  where dedupe_key is not null and status in ('pending', 'running');

------------------------------------------------------------------------------
-- 2. core: jurisdictions, sessions, chambers, districts
------------------------------------------------------------------------------

create table core.jurisdictions (
  id text primary key,                           -- 'ocd-jurisdiction/country:us/state:wa/government'
  kind text not null check (kind in ('federal', 'state', 'territory', 'district', 'county', 'city')),
  name text not null,
  abbr text not null,                            -- 'wa', 'us'
  fips text,
  timezone text not null,                        -- 'America/Los_Angeles'; legislative dates use this zone
  legislature_name text not null,
  live_since date                                -- null until the state's live scrapers are on (section 19)
);
-- Abbreviations are unique among states, territories, and the federal level only; county names repeat.
create unique index jurisdictions_abbr on core.jurisdictions (abbr, kind) where kind in ('federal', 'state', 'territory', 'district');

create table core.chambers (
  id text primary key,                           -- 'wa-lower', 'wa-upper', 'ne-legislature', 'us-lower'
  jurisdiction_id text not null references core.jurisdictions,
  kind text not null check (kind in ('lower', 'upper', 'unicameral', 'joint')),
  name text not null,                            -- 'House of Representatives'
  member_title text not null,                    -- 'Representative', 'Senator'
  seats smallint,
  term_years smallint,
  unique (jurisdiction_id, kind)
);

create table core.sessions (
  id uuid primary key default uuid_v7(),
  jurisdiction_id text not null references core.jurisdictions,
  parent_id uuid references core.sessions,       -- a special session points to its two-year session
  identifier text not null,                      -- '2025-2026', '2025-1st-special', '119'
  name text not null,
  kind text not null check (kind in ('biennium', 'regular', 'special', 'congress')),
  bill_numbering boolean not null,               -- true when bill numbers are unique within this session
  start_date date,
  end_date date,
  unique (jurisdiction_id, identifier)
);

create table core.session_cutoffs (
  id uuid primary key default uuid_v7(),
  session_id uuid not null references core.sessions,
  kind text not null check (kind in (
    'policy_committee_origin', 'fiscal_committee_origin', 'floor_origin',
    'policy_committee_opposite', 'fiscal_committee_opposite', 'floor_opposite',
    'concurrence', 'sine_die', 'other')),
  chamber_id text references core.chambers,      -- null when it applies to both chambers
  cutoff_on date not null,
  label text not null,                           -- the legislature's own wording
  exempt_note text,                              -- for example, bills necessary to implement the budget
  source_url text not null,
  unique (session_id, kind, chamber_id)
);

-- Census TIGER shapes, one row per district per redistricting plan.
create table core.districts (
  id uuid primary key default uuid_v7(),
  chamber_id text not null references core.chambers,
  plan_year smallint not null,                   -- year the map took effect, for example 2022
  valid_from date not null,
  valid_to date,                                 -- null = current map
  code text not null,                            -- '43', 'AL' for an at-large seat
  name text not null,
  seats smallint not null default 1,
  geoid text,                                    -- TIGER GEOID
  geom geography(MultiPolygon, 4326) not null,
  centroid geography(Point, 4326) not null,
  population integer,
  unique (chamber_id, plan_year, code)
);
create index districts_geom on core.districts using gist (geom);

-- Tile position for the district map (section 15), one per district per layout.
create table core.district_tiles (
  district_id uuid primary key references core.districts on delete cascade,
  col smallint not null,
  row smallint not null,
  checked_by text,                               -- the person who reviewed the layout
  checked_at timestamptz
);

------------------------------------------------------------------------------
-- 3. core: people, roles, committees
------------------------------------------------------------------------------

create table core.people (
  id uuid primary key default uuid_v7(),
  ocd_person_id text unique,
  bioguide_id text unique,
  full_name text not null,
  given_name text,
  family_name text,
  sort_name text not null,
  image_url text,
  contact jsonb not null default '{}',           -- offices, phones, emails as published
  links jsonb not null default '[]',
  first_session_id uuid references core.sessions, -- for tenure in the seat chart
  raw_object_id bigint references ingest.raw_objects,
  last_run_id bigint references ingest.runs,
  updated_at timestamptz not null default now()
);
create index people_name_trgm on core.people using gin (full_name gin_trgm_ops);

-- One row per stretch of service. Party switches and new districts start a new row.
create table core.person_roles (
  id uuid primary key default uuid_v7(),
  person_id uuid not null references core.people,
  chamber_id text not null references core.chambers,
  district_id uuid references core.districts,
  seat_label text,                               -- 'Position 1' for a Washington House seat
  party text not null,                           -- 'Democratic', 'Republican', 'Independent', ...
  title text,                                    -- 'Majority Leader'
  start_date date not null,
  end_date date,
  end_reason text check (end_reason in ('term_end', 'resigned', 'died', 'appointed_elsewhere', 'expelled', 'party_change', 'redistricting', 'other')),
  exclude using gist (person_id with =, chamber_id with =, daterange(start_date, end_date, '[)') with &&)
);
create index person_roles_current on core.person_roles (chamber_id, district_id) where end_date is null;

create table core.committees (
  id uuid primary key default uuid_v7(),
  jurisdiction_id text not null references core.jurisdictions,
  chamber_id text references core.chambers,      -- null for a joint committee
  parent_id uuid references core.committees,     -- subcommittees
  name text not null,
  short_name text,
  kind text not null default 'other' check (kind in ('policy', 'fiscal', 'rules', 'other')),
  classification text not null default 'committee' check (classification in ('committee', 'subcommittee', 'joint', 'select', 'conference')),
  active boolean not null default true,
  source_key text unique,
  raw_object_id bigint references ingest.raw_objects,
  last_run_id bigint references ingest.runs
);

create table core.committee_members (
  id uuid primary key default uuid_v7(),
  committee_id uuid not null references core.committees,
  person_id uuid not null references core.people,
  session_id uuid not null references core.sessions,
  role text not null default 'member' check (role in ('chair', 'vice_chair', 'ranking', 'assistant_ranking', 'member')),
  start_date date,
  end_date date,
  unique (committee_id, person_id, session_id, role)
);
create index committee_members_person on core.committee_members (person_id, session_id);

------------------------------------------------------------------------------
-- 4. core: bills and their children
------------------------------------------------------------------------------

create table core.bills (
  id uuid primary key default uuid_v7(),
  jurisdiction_id text not null references core.jurisdictions,
  session_id uuid not null references core.sessions,   -- the numbering session (biennium or Congress)
  origin_chamber_id text references core.chambers,
  bill_type text not null,                       -- 'HB', 'SB', 'HJM', 'HJR', 'HCR', 'HR', 'S', 'HJRES', ...
  base_number integer not null,                  -- 1234; Washington S/E/2S prefixes are not part of identity
  identifier text not null,                      -- display form: 'HB 1234'
  title text not null,
  short_title text,
  description text,
  classification text[] not null default '{}',   -- Open Civic Data: 'bill', 'resolution', 'joint resolution', ...
  subjects text[] not null default '{}',         -- as the source publishes them; topics live in core.bill_topics
  stage text not null check (stage in (
    'introduced', 'in_committee', 'passed_committee', 'passed_origin', 'in_second_chamber',
    'passed_both', 'to_executive', 'enacted', 'vetoed', 'dead')),
  introduced_on date,
  last_action_on date,
  executive_action text check (executive_action in ('signed', 'partial_veto', 'vetoed', 'without_signature', 'veto_overridden')),
  enacted_on date,
  effective_on date,
  session_law_cite text,                         -- 'Chapter 123, Laws of 2027'
  content_hash bytea not null,                   -- SHA-256 of the normalized snapshot (section 5)
  first_seen_at timestamptz not null default now(),
  changed_at timestamptz not null,               -- moves only when content_hash changes
  removed_at timestamptz,                        -- the source stopped publishing the bill
  raw_object_id bigint references ingest.raw_objects,
  last_run_id bigint references ingest.runs,
  search tsvector generated always as (
    setweight(to_tsvector('english', identifier), 'A') ||
    setweight(to_tsvector('english', title), 'B') ||
    setweight(to_tsvector('english', coalesce(description, '')), 'C')) stored,
  unique (session_id, bill_type, base_number)
);
create index bills_search on core.bills using gin (search);
create index bills_jur_stage on core.bills (jurisdiction_id, session_id, stage);
create index bills_last_action on core.bills (jurisdiction_id, last_action_on desc);
create index bills_title_trgm on core.bills using gin (title gin_trgm_ops);

-- Every source key that maps to a bill. Two sources for one state meet here (section 5).
create table core.bill_source_ids (
  source text not null,                          -- 'wa-wslws', 'openstates', 'govinfo'
  source_key text not null,                      -- 'ocd-bill/...', '2025-26/HB 1234', 'us-119-hr-3427'
  bill_id uuid not null references core.bills on delete cascade,
  primary key (source, source_key)
);
create index bill_source_ids_bill on core.bill_source_ids (bill_id);

create table core.bill_relations (
  id uuid primary key default uuid_v7(),
  bill_id uuid not null references core.bills on delete cascade,
  related_bill_id uuid references core.bills,    -- null when the related bill is not stored yet
  related_identifier text,                       -- as the source wrote it
  kind text not null check (kind in ('companion', 'replaces', 'replaced_by', 'prior_session', 'similar', 'other')),
  source text not null,                          -- 'source' or the ML model name for 'similar'
  unique (bill_id, related_bill_id, kind)
);

create table core.bill_sponsors (
  id uuid primary key default uuid_v7(),
  bill_id uuid not null references core.bills on delete cascade,
  person_id uuid references core.people,         -- null when the name did not match a person
  committee_id uuid references core.committees,  -- some bills are sponsored by a committee
  name_raw text not null,
  kind text not null check (kind in ('primary', 'cosponsor', 'requester')),
  ordinal smallint not null,
  added_on date,
  removed_on date
);
create unique index bill_sponsors_person on core.bill_sponsors (bill_id, person_id, kind) where person_id is not null;

create table core.bill_actions (
  id uuid primary key default uuid_v7(),
  bill_id uuid not null references core.bills on delete cascade,
  ordinal integer not null,                      -- display order; not part of identity
  acted_on date not null,
  chamber_id text references core.chambers,      -- null for executive or other actors
  actor text not null default 'chamber' check (actor in ('chamber', 'committee', 'executive', 'other')),
  committee_id uuid references core.committees,
  description text not null,
  classification text[] not null default '{}',
  action_hash bytea not null,                    -- SHA-256(acted_on, chamber, normalized description)
  occurrence smallint not null default 1,        -- 2 for the second identical action on that day
  removed_at timestamptz,
  raw_object_id bigint references ingest.raw_objects,
  last_run_id bigint references ingest.runs,
  unique (bill_id, action_hash, occurrence)
);
create index bill_actions_bill_date on core.bill_actions (bill_id, acted_on, ordinal);

create table core.bill_versions (
  id uuid primary key default uuid_v7(),
  bill_id uuid not null references core.bills on delete cascade,
  source_version_key text not null,              -- stable id from the source; never the URL alone
  version_label text not null,                   -- 'Original', 'SHB', 'E2SSB', 'Enrolled'
  note text,
  version_date date,
  ordinal smallint not null,
  url text not null,
  media_type text,
  text_sha256 bytea,                             -- null until the text is fetched
  text_object_key text,                          -- extracted plain text in R2
  html_object_key text,
  pdf_object_key text,
  page_count smallint,
  removed_at timestamptz,
  raw_object_id bigint references ingest.raw_objects,
  last_run_id bigint references ingest.runs,
  unique (bill_id, source_version_key)
);

-- Sections of a version, the base text for amendment drafts (section 16).
create table core.bill_version_sections (
  id uuid primary key default uuid_v7(),
  version_id uuid not null references core.bill_versions on delete cascade,
  ordinal smallint not null,
  heading text not null,                         -- 'Sec. 1.', 'NEW SECTION. Sec. 4.'
  amends_cite text,                              -- 'RCW 49.46.020' when the section amends a statute
  change_kind text check (change_kind in ('amend', 'new', 'repeal', 'recodify', 'none')),
  body text not null,
  char_start integer not null,
  char_end integer not null,
  unique (version_id, ordinal)
);

create table core.bill_version_lines (
  version_id uuid not null references core.bill_versions on delete cascade,
  page smallint not null,
  line smallint not null,
  char_start integer not null,
  char_end integer not null,
  primary key (version_id, page, line)
);

create table core.bill_documents (
  id uuid primary key default uuid_v7(),
  bill_id uuid not null references core.bills on delete cascade,
  version_id uuid references core.bill_versions,
  kind text not null check (kind in ('bill_report', 'committee_report', 'digest', 'veto_message', 'session_law', 'other')),
  title text not null,
  published_on date,
  url text not null,
  object_key text,
  sha256 bytea,
  unique (bill_id, url)
);

create table core.amendments (
  id uuid primary key default uuid_v7(),
  bill_id uuid not null references core.bills on delete cascade,
  version_id uuid references core.bill_versions, -- the text it amends
  identifier text not null,                      -- '1427-S AMH ORTI 123'
  sponsor_person_id uuid references core.people,
  sponsor_name_raw text,
  chamber_id text references core.chambers,
  committee_id uuid references core.committees,  -- null for a floor amendment
  status text not null check (status in ('drafted', 'offered', 'adopted', 'failed', 'withdrawn', 'ruled_out', 'not_considered')),
  offered_on date,
  resolved_on date,
  description text,
  url text,
  object_key text,
  source_key text not null unique,
  removed_at timestamptz,
  raw_object_id bigint references ingest.raw_objects,
  last_run_id bigint references ingest.runs
);
create index amendments_bill on core.amendments (bill_id);

create table core.summaries (
  id uuid primary key default uuid_v7(),
  version_id uuid not null references core.bill_versions on delete cascade,
  compare_to_version_id uuid references core.bill_versions, -- set for "what changed" notes
  style text not null check (style in ('plain', 'professional', 'what_changed')),
  prompt_version text not null,
  model text not null,
  body text not null,
  created_at timestamptz not null default now(),
  unique nulls not distinct (version_id, compare_to_version_id, style, prompt_version)
);

------------------------------------------------------------------------------
-- 5. core: topics
------------------------------------------------------------------------------

create table core.topics (
  id text primary key,                           -- 'labor', 'labor.minimum-wage'
  parent_id text references core.topics,
  name text not null
);

create table core.subject_topic_map (
  jurisdiction_id text not null references core.jurisdictions,
  source_subject text not null,
  topic_id text not null references core.topics,
  primary key (jurisdiction_id, source_subject, topic_id)
);

create table core.bill_topics (
  bill_id uuid not null references core.bills on delete cascade,
  topic_id text not null references core.topics,
  source text not null check (source in ('subject_map', 'model', 'manual')),
  primary key (bill_id, topic_id)
);

------------------------------------------------------------------------------
-- 6. core: votes (section 15)
------------------------------------------------------------------------------

create table core.votes (
  id uuid primary key default uuid_v7(),
  session_id uuid not null references core.sessions,
  chamber_id text not null references core.chambers,
  bill_id uuid references core.bills,            -- null for votes not on a bill (nominations, rules)
  amendment_id uuid references core.amendments,
  committee_id uuid references core.committees,  -- null = floor vote
  voted_on date not null,
  voted_at timestamptz,                          -- only when the source gives a time
  motion text not null,
  motion_kind text not null check (motion_kind in (
    'passage', 'amendment', 'committee', 'procedural', 'concurrence', 'override', 'cloture', 'reconsider', 'other')),
  direction smallint check (direction in (-1, 1)), -- +1 when an aye moves the bill forward
  threshold text not null check (threshold in (
    'majority_elected', 'majority_voting', 'majority_committee',
    'two_thirds_elected', 'two_thirds_present', 'three_fifths_elected', 'sixty_percent_voting', 'other')),
  record_kind text not null check (record_kind in ('roll_call', 'voice', 'committee_report', 'unrecorded')),
  result text check (result in ('pass', 'fail')),
  reported_counts jsonb not null default '{}',   -- counts as the source printed them
  counts_match boolean,                          -- false holds the vote's alerts until a person checks it
  checked_by text,
  checked_at timestamptz,
  source_key text not null unique,
  removed_at timestamptz,
  raw_object_id bigint references ingest.raw_objects,
  last_run_id bigint references ingest.runs
);
create index votes_bill on core.votes (bill_id, voted_on);
create index votes_chamber_date on core.votes (chamber_id, voted_on desc);

create table core.vote_casts (
  id uuid primary key default uuid_v7(),
  vote_id uuid not null references core.votes on delete cascade,
  person_id uuid references core.people,
  name_raw text not null,
  position text not null check (position in (
    'aye', 'nay', 'present', 'not_voting', 'excused', 'absent', 'paired_aye', 'paired_nay',
    'do_pass', 'do_not_pass', 'without_recommendation', 'refer')),  -- the last four are report signatures
  party_at_vote text,
  district_at_vote text,
  seat_label text
);
create unique index vote_casts_person on core.vote_casts (vote_id, person_id) where person_id is not null;
create index vote_casts_person_lookup on core.vote_casts (person_id, vote_id);

------------------------------------------------------------------------------
-- 7. core: hearings and testimony (sections 7, 18)
------------------------------------------------------------------------------

create table core.hearings (
  id uuid primary key default uuid_v7(),
  jurisdiction_id text not null references core.jurisdictions,
  session_id uuid references core.sessions,
  chamber_id text references core.chambers,
  committee_id uuid references core.committees,
  kind text not null default 'committee' check (kind in ('committee', 'joint_committee', 'work_session', 'floor', 'other')),
  starts_at timestamptz not null,
  ends_at timestamptz,
  location text,
  status text not null default 'scheduled' check (status in ('scheduled', 'changed', 'cancelled', 'held')),
  agenda_url text,
  video_url text,
  source_key text not null unique,
  content_hash bytea not null,                   -- drives hearing.changed events
  removed_at timestamptz,
  raw_object_id bigint references ingest.raw_objects,
  last_run_id bigint references ingest.runs
);
create index hearings_upcoming on core.hearings (jurisdiction_id, starts_at);

-- Agenda items. Replaces the hearing_bills name used in earlier drafts.
create table core.hearing_items (
  id uuid primary key default uuid_v7(),
  hearing_id uuid not null references core.hearings on delete cascade,
  ordinal smallint not null,
  bill_id uuid references core.bills,
  item_kind text not null check (item_kind in ('public_hearing', 'executive_action', 'work_session', 'other')),
  description text,
  testimony_key text,                            -- CSI agenda item id, used by the testimony adapter
  unique (hearing_id, ordinal)
);
create index hearing_items_bill on core.hearing_items (bill_id);

create table core.orgs (
  id uuid primary key default uuid_v7(),
  name text not null,
  normalized_name text not null unique,
  website text,
  pdc_filer_id text unique,
  merged_into uuid references core.orgs,         -- set when a review merges this org into another
  created_at timestamptz not null default now()
);
create index orgs_name_trgm on core.orgs using gin (normalized_name gin_trgm_ops);

create table core.org_aliases (
  alias_normalized text primary key,
  org_id uuid not null references core.orgs,
  source text not null,
  created_by text not null,                      -- 'matcher' or the reviewer's name
  created_at timestamptz not null default now()
);

create table core.org_match_queue (
  id uuid primary key default uuid_v7(),
  raw_name text not null,
  normalized_name text not null,
  candidate_org_id uuid references core.orgs,
  score real,
  source text not null,
  status text not null default 'open' check (status in ('open', 'matched', 'new_org', 'ignored')),
  resolved_by text,
  resolved_at timestamptz,
  unique (normalized_name, source)
);

-- Organizations only. Individuals are counted in core.testimony_counts, never named (RCW 42.56.070).
create table core.testimony (
  id uuid primary key default uuid_v7(),
  hearing_item_id uuid not null references core.hearing_items on delete cascade,
  bill_id uuid references core.bills,
  org_id uuid not null references core.orgs,
  position text not null check (position in ('pro', 'con', 'other')),
  mode text not null check (mode in ('testify', 'position_only', 'written')),
  remote boolean,
  people_count smallint not null default 1,      -- people who signed in for the org
  source_key text not null unique,
  raw_object_id bigint references ingest.raw_objects,
  last_run_id bigint references ingest.runs
);
create index testimony_bill on core.testimony (bill_id, position);
create index testimony_org on core.testimony (org_id);

create table core.testimony_counts (
  hearing_item_id uuid not null references core.hearing_items on delete cascade,
  position text not null check (position in ('pro', 'con', 'other')),
  mode text not null check (mode in ('testify', 'position_only', 'written')),
  individual_count integer not null,
  last_run_id bigint references ingest.runs,
  primary key (hearing_item_id, position, mode)
);

------------------------------------------------------------------------------
-- 8. core: current law, fiscal notes, lobbying, PAC money (section 18)
------------------------------------------------------------------------------

create table core.statutes (
  id uuid primary key default uuid_v7(),
  jurisdiction_id text not null references core.jurisdictions,
  cite text not null,                            -- 'RCW 49.46.020'
  title text,
  body text not null,
  as_of date not null,
  url text not null,
  sha256 bytea not null,
  unique (jurisdiction_id, cite, as_of)
);

create table core.fiscal_notes (
  id uuid primary key default uuid_v7(),
  bill_id uuid not null references core.bills on delete cascade,
  version_id uuid references core.bill_versions,
  agency text not null,
  published_on date not null,
  amounts jsonb not null,                        -- {"2027-29": {"general_fund": 1200000, ...}, ...}
  fte numeric(8, 2),
  local_impact boolean,
  source_url text not null,
  object_key text,
  parse_status text not null default 'parsed' check (parse_status in ('parsed', 'needs_review', 'failed')),
  unique (bill_id, version_id, agency, published_on)
);

create table core.lobby_reports (
  id uuid primary key default uuid_v7(),
  jurisdiction_id text not null references core.jurisdictions,
  org_id uuid references core.orgs,              -- the client (employer); null until matched
  client_name_raw text not null,
  lobbyist_name text not null,                   -- a registered lobbyist or firm, published by the PDC
  period_start date not null,
  period_end date not null,
  compensation numeric(14, 2),
  expenses numeric(14, 2),
  subjects text[] not null default '{}',
  source_key text not null unique,
  raw_object_id bigint references ingest.raw_objects,
  last_run_id bigint references ingest.runs
);
create index lobby_reports_org on core.lobby_reports (org_id, period_start);

create table core.lobby_bill_links (
  org_id uuid not null references core.orgs,
  bill_id uuid not null references core.bills on delete cascade,
  period_start date not null,
  via text not null check (via in ('testimony', 'report')),
  evidence jsonb not null,                       -- testimony id, or report source_key and page
  primary key (org_id, bill_id, period_start, via)
);

-- PAC money to legislators only. No individual donors are stored.
create table core.pacs (
  id uuid primary key default uuid_v7(),
  jurisdiction_id text not null references core.jurisdictions,
  name text not null,
  filer_id text not null,
  org_id uuid references core.orgs,
  unique (jurisdiction_id, filer_id)
);

create table core.pac_contributions (
  id uuid primary key default uuid_v7(),
  pac_id uuid not null references core.pacs,
  person_id uuid references core.people,
  recipient_name_raw text not null,
  amount numeric(12, 2) not null,
  contributed_on date not null,
  election_year smallint,
  source_key text not null unique,
  raw_object_id bigint references ingest.raw_objects
);
create index pac_contributions_person on core.pac_contributions (person_id, contributed_on);

create table core.civic_links (
  jurisdiction_id text not null references core.jurisdictions,
  kind text not null check (kind in ('comment_form', 'testimony_signup', 'election_office', 'voter_registration', 'ballot_lookup', 'other')),
  url_pattern text not null,                     -- may hold {bill}, {session}, {hearing}
  label text not null,
  checked_on date not null,
  primary key (jurisdiction_id, kind)
);

------------------------------------------------------------------------------
-- 9. core: events
------------------------------------------------------------------------------

-- Deduplication lives in this unpartitioned table, because a unique key on the partitioned
-- event table must include detected_at and so cannot stop a repeat (section 19 fix).
create table core.event_keys (
  id bigint generated always as identity primary key,
  bill_id uuid not null references core.bills,
  type text not null check (type in (
    'bill.introduced', 'action.added', 'action.removed', 'stage.changed', 'version.added',
    'sponsor.changed', 'vote.recorded', 'amendment.changed', 'hearing.scheduled', 'hearing.changed',
    'fiscal_note.added', 'bill.enacted', 'bill.vetoed', 'bill.removed')),
  dedupe_key text not null,
  unique (bill_id, type, dedupe_key)
);

create table core.bill_events (
  event_id bigint not null references core.event_keys,
  bill_id uuid not null,
  type text not null,
  occurred_on date,                              -- when the legislature acted
  detected_at timestamptz not null default now(),
  payload_version smallint not null default 1,
  payload jsonb not null,
  run_id bigint not null references ingest.runs,
  primary key (event_id, detected_at)
) partition by range (detected_at);
create index bill_events_bill on core.bill_events (bill_id, detected_at desc);

select partman.create_parent(
  p_parent_table := 'core.bill_events',
  p_control := 'detected_at',
  p_interval := '1 month',
  p_premake := 3);
-- Run `call partman.run_maintenance_proc();` daily (pg_cron on Supabase, or the worker's cron) so
-- future partitions exist before they are needed.

-- Write an event only when its key is new. Returns the event id, or null for a repeat.
create or replace function core.record_event(
  p_bill_id uuid, p_type text, p_dedupe_key text, p_occurred_on date, p_payload jsonb, p_run_id bigint)
returns bigint language plpgsql as $$
declare v_id bigint;
begin
  insert into core.event_keys (bill_id, type, dedupe_key)
  values (p_bill_id, p_type, p_dedupe_key)
  on conflict do nothing
  returning id into v_id;
  if v_id is null then
    return null;
  end if;
  insert into core.bill_events (event_id, bill_id, type, occurred_on, payload, run_id)
  values (v_id, p_bill_id, p_type, p_occurred_on, p_payload, p_run_id);
  return v_id;
end $$;

------------------------------------------------------------------------------
-- 10. ml (deferred; tables exist so the web app can read empty results)
------------------------------------------------------------------------------

create table ml.models (
  id uuid primary key default uuid_v7(),
  name text not null,
  version text not null,
  trained_at timestamptz not null,
  train_window daterange,
  metrics jsonb not null default '{}',
  artifact_key text,
  unique (name, version)
);

-- One row per version per embedding model. Each model gets its own index on a cast, for example:
-- create index on ml.version_embeddings using hnsw ((embedding::vector(768)) vector_cosine_ops) where model = 'nomic-embed-text-v1.5';
create table ml.version_embeddings (
  version_id uuid not null references core.bill_versions on delete cascade,
  model text not null,
  dims smallint not null,
  embedding vector not null,
  created_at timestamptz not null default now(),
  primary key (version_id, model),
  check (vector_dims(embedding) = dims)
);

create table ml.bill_features (
  bill_id uuid not null references core.bills,
  as_of date not null,
  feature_version text not null,
  features jsonb not null,
  primary key (bill_id, as_of, feature_version)
);

create table ml.predictions (
  id uuid primary key default uuid_v7(),
  bill_id uuid not null references core.bills,
  model_id uuid not null references ml.models,
  as_of date not null,
  target text not null,                          -- 'advance', 'enact', 'floor_ayes'
  value double precision not null,
  low double precision,
  high double precision,
  top_factors jsonb not null default '[]',
  unique (bill_id, model_id, as_of, target)
);

create table ml.legislator_scores (
  person_id uuid not null references core.people,
  session_id uuid not null references core.sessions,
  model_id uuid not null references ml.models,
  ideal_point double precision,
  std_error double precision,
  party_unity double precision,                  -- section 15 formula
  missed_vote_rate double precision,
  bipartisan_cosponsor_rate double precision,
  primary key (person_id, session_id, model_id)
);

create table ml.bill_similarity (
  bill_a uuid not null references core.bills,
  bill_b uuid not null references core.bills,
  model_id uuid not null references ml.models,
  cosine real not null,
  jaccard real,
  primary key (bill_a, bill_b, model_id),
  check (bill_a < bill_b)
);

create table ml.topic_trends (
  topic_id text not null references core.topics,
  jurisdiction_id text not null references core.jurisdictions,
  week date not null,
  bill_count integer not null,
  z_score double precision,
  primary key (topic_id, jurisdiction_id, week)
);

------------------------------------------------------------------------------
-- 16. Grants: one writer per schema (AGENTS.md rule 2)
------------------------------------------------------------------------------

revoke all on schema os, ingest, core, app, ml from public;

grant usage on schema os to kestrel_scraper, kestrel_normalizer;
grant all on schema os to kestrel_scraper;
alter default privileges in schema os grant select on tables to kestrel_normalizer;

grant usage on schema ingest to kestrel_ingest, kestrel_normalizer, kestrel_ml, kestrel_web;
grant select, insert, update on all tables in schema ingest to kestrel_ingest, kestrel_normalizer;
grant select, insert on ingest.jobs to kestrel_web, kestrel_ml;            -- report and ML jobs
grant select on ingest.runs, ingest.freshness_targets to kestrel_web;     -- health page

grant usage on schema core to kestrel_normalizer, kestrel_ingest, kestrel_ml, kestrel_web;
grant select, insert, update, delete on all tables in schema core to kestrel_normalizer;
grant select on all tables in schema core to kestrel_ingest, kestrel_ml, kestrel_web;
grant execute on function core.record_event(uuid, text, text, date, jsonb, bigint) to kestrel_normalizer;
grant usage on schema partman to kestrel_normalizer;
grant references (id) on core.event_keys to kestrel_web, kestrel_ingest;

grant usage on schema ml to kestrel_ml, kestrel_web;
grant select, insert, update, delete on all tables in schema ml to kestrel_ml;
grant select on all tables in schema ml to kestrel_web;
grant usage on all sequences in schema core, ingest to kestrel_normalizer, kestrel_ingest;
grant usage on all sequences in schema ingest to kestrel_web, kestrel_ml;

-- Tables created by later migrations get the same grants. Run the migrations as the same owner role.
alter default privileges in schema core grant select, insert, update, delete on tables to kestrel_normalizer;
alter default privileges in schema core grant select on tables to kestrel_ingest, kestrel_ml, kestrel_web;
alter default privileges in schema ingest grant select, insert, update on tables to kestrel_ingest, kestrel_normalizer;
alter default privileges in schema ml grant select, insert, update, delete on tables to kestrel_ml;
alter default privileges in schema ml grant select on tables to kestrel_web;
alter default privileges in schema core, ingest grant usage on sequences to kestrel_normalizer, kestrel_ingest, kestrel_web;

-- Worker roles run outside a user session, so they bypass app row-level security.
-- On Supabase, run these two lines as the postgres role.
alter role kestrel_ingest bypassrls;
alter role kestrel_billing bypassrls;
