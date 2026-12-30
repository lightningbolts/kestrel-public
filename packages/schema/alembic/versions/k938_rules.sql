-- Alembic revision k938_rules (K-938, decision 0839).

-- Agency rules: administrative codes, the registers that publish rule filings, and how filings
-- group into rulemakings. Made for every jurisdiction; Washington's WAC and State Register are
-- the first. Kept apart from core.statute_*: the statute load marks unseen nodes removed per
-- jurisdiction, and core.statute_codes holds one code per jurisdiction.
-- Only the normalizer writes these tables (rule 2). Rule events go through
-- core.record_rule_event() only (rule 26). Contact people are never stored: a filing links to
-- its source instead (decision 0839).
set local lock_timeout = '10s';
set local statement_timeout = '10min';

-- One row per administrative code Kestrel stores: the WAC now, the CFR and other states later.
-- No foreign key to core.jurisdictions, as in core.statute_codes: a fresh database seeds none.
create table core.rule_codes (
  code text primary key check (code = lower(code)),  -- 'wac', 'cfr'
  jurisdiction_id text not null,
  name text not null,                            -- 'Washington Administrative Code'
  short text not null,                           -- 'WAC'
  source text not null,                          -- the ingest adapter: 'wa-wac'
  time_zone text not null,                       -- 'America/Los_Angeles'
  home_url text not null,
  section_count integer not null default 0 check (section_count >= 0),
  loaded_at timestamptz not null default now()
);
create index rule_codes_jurisdiction on core.rule_codes (jurisdiction_id);

-- The browse tree, one row per title, chapter, and section, the same shape as core.statute_nodes.
-- A section the code repealed keeps its row with status 'repealed' and the source's disposition
-- words; a node the source stops listing gets removed_at.
create table core.rule_nodes (
  id uuid primary key default uuid_v7(),
  code text not null references core.rule_codes,
  cite text not null,                            -- 'WAC 16', 'WAC 16-104', 'WAC 16-104-150'
  level text not null check (level in ('title', 'chapter', 'section')),
  parent_cite text,
  sort_key text not null,
  heading text,
  status text not null default 'current' check (status in ('current', 'repealed')),
  disposition text,                              -- 'Repealed by WSR 87-16-075 (Order 1945), filed 8/4/87.'
  source_url text not null,
  official_url text not null,
  source_stamp text,                             -- the listing's date and size
  depth smallint not null default 0 check (depth >= 0),
  section_count integer not null default 0 check (section_count >= 0),
  child_count integer not null default 0 check (child_count >= 0),
  first_seen_at timestamptz not null default now(),
  changed_at timestamptz not null default now(),
  removed_at timestamptz,
  last_run_id bigint references ingest.runs,
  constraint rule_nodes_section_count_non_section check (level <> 'section' or section_count = 0),
  unique (code, cite)
);
create index rule_nodes_children on core.rule_nodes (code, parent_cite, sort_key);
create index rule_nodes_roots on core.rule_nodes (code, sort_key) where depth = 0 and removed_at is null;
create index rule_nodes_run on core.rule_nodes (last_run_id);
create index rule_nodes_cite on core.rule_nodes (lower(cite) text_pattern_ops) where removed_at is null;
create index rule_nodes_heading on core.rule_nodes using gin (to_tsvector('simple', coalesce(heading, '')))
  where removed_at is null;

-- One row per section per as-of date, like core.statutes. sha256 covers title, body, and
-- history; the same hash writes nothing (rule 4).
create table core.rule_texts (
  id uuid primary key default uuid_v7(),
  code text not null references core.rule_codes,
  cite text not null,
  title text,
  body text not null,
  history text,
  as_of date not null,                           -- in the code's zone (rule 7)
  url text not null,
  sha256 bytea not null,
  first_seen_at timestamptz not null default now(),
  raw_object_id bigint references ingest.raw_objects,
  last_run_id bigint references ingest.runs,
  unique (code, cite, as_of)
);
create index rule_texts_raw on core.rule_texts (raw_object_id);
create index rule_texts_run on core.rule_texts (last_run_id);
create index rule_texts_search on core.rule_texts using gin (to_tsvector('english', coalesce(title, '') || ' ' || body));

-- Rulemaking agencies, boards, and commissions. normalized_name is lower case with
-- punctuation and runs of spaces removed; "Health, Department of" and "DEPARTMENT OF HEALTH"
-- are kept apart only by the source's own order of words.
create table core.agencies (
  id uuid primary key default uuid_v7(),
  jurisdiction_id text not null references core.jurisdictions,
  name text not null,                            -- 'Agriculture, Department of'
  normalized_name text not null,
  parent_id uuid references core.agencies,       -- the agency a board files under
  code_titles text[] not null default '{}',      -- the WAC titles the source links to it: '{16}'
  source_url text,
  first_seen_at timestamptz not null default now(),
  changed_at timestamptz not null default now(),
  last_run_id bigint references ingest.runs,
  unique (jurisdiction_id, normalized_name)
);
create index agencies_parent on core.agencies (parent_id);
create index agencies_run on core.agencies (last_run_id);
create index agencies_titles on core.agencies using gin (code_titles);

-- One rulemaking: the filings from a preproposal to a final rule, grouped by the earlier filing
-- each one cites. key is the earliest document number in the chain. stage is the newest
-- filing's; next_on is its next date (a hearing, the comment deadline, or the effective date).
create table core.rulemakings (
  id uuid primary key default uuid_v7(),
  jurisdiction_id text not null references core.jurisdictions,
  key text not null,                             -- '26-13-106'
  agency_id uuid references core.agencies,
  title text,
  stage text not null check (stage in (
    'preproposal', 'proposed', 'supplemental', 'expedited', 'emergency', 'final', 'withdrawn')),
  stage_on date,                                 -- the newest filing's filed date; null if none says
  next_kind text check (next_kind in ('hearing', 'comments_close', 'intended_adoption', 'effective', 'expires')),
  next_on date,
  first_filed_on date,
  filing_count integer not null default 1 check (filing_count >= 1),
  first_seen_at timestamptz not null default now(),
  changed_at timestamptz not null default now(),
  last_run_id bigint references ingest.runs,
  unique (jurisdiction_id, key),
  check ((next_kind is null) = (next_on is null))
);
create index rulemakings_recent on core.rulemakings (jurisdiction_id, stage_on desc, key);
create index rulemakings_agency on core.rulemakings (agency_id, stage_on desc);
create index rulemakings_next on core.rulemakings (next_on) where next_on is not null;
create index rulemakings_run on core.rulemakings (last_run_id);

-- One register filing. Contact names, phone numbers, and emails are not stored; source_url is
-- the filing itself.
create table core.rule_filings (
  id uuid primary key default uuid_v7(),
  jurisdiction_id text not null references core.jurisdictions,
  document_number text not null,                 -- '26-24-057'
  issue text,                                    -- '26-24'
  kind text not null check (kind in (
    'preproposal', 'proposed', 'supplemental', 'expedited', 'emergency', 'final', 'withdrawal',
    'notice', 'other')),
  source_kind text not null,                     -- the source's words: 'PROPOSED RULES'
  agency_id uuid references core.agencies,
  rulemaking_id uuid references core.rulemakings on delete set null,
  title text,
  summary text,
  filed_on date,                                 -- dates in the jurisdiction's zone (rule 7)
  published_on date,
  comments_close_on date,
  intended_adoption_on date,
  effective_on date,
  expires_on date,
  prior_numbers text[] not null default '{}',    -- the earlier filings it continues: '{26-13-106}'
  source_url text not null,
  source_stamp text,                             -- the listing's date and size
  source_key text not null unique,               -- 'wa-wsr:26-24-057'
  content_hash bytea not null,
  first_seen_at timestamptz not null default now(),
  changed_at timestamptz not null default now(),
  raw_object_id bigint references ingest.raw_objects,
  last_run_id bigint references ingest.runs,
  search tsvector generated always as (
    setweight(to_tsvector('english', document_number), 'A') ||
    setweight(to_tsvector('english', coalesce(title, '')), 'B') ||
    setweight(to_tsvector('english', coalesce(summary, '')), 'C')) stored,
  unique (jurisdiction_id, document_number)
);
create index rule_filings_published on core.rule_filings (jurisdiction_id, published_on desc, document_number);
create index rule_filings_filed on core.rule_filings (jurisdiction_id, filed_on desc, document_number);
create index rule_filings_open_comments on core.rule_filings (comments_close_on, jurisdiction_id)
  where comments_close_on is not null;
create index rule_filings_agency on core.rule_filings (agency_id, filed_on desc);
create index rule_filings_rulemaking on core.rule_filings (rulemaking_id, filed_on);
create index rule_filings_prior on core.rule_filings using gin (prior_numbers);
create index rule_filings_raw on core.rule_filings (raw_object_id);
create index rule_filings_run on core.rule_filings (last_run_id);
create index rule_filings_search on core.rule_filings using gin (search);
create index rule_filings_title_trgm on core.rule_filings using gin (title gin_trgm_ops);

-- The code sections a filing adds, amends, or repeals, from its rule text and its list of rules
-- affected; 'mentions' is a section a preproposal names as its subject. cite may name a chapter.
create table core.rule_filing_sections (
  id uuid primary key default uuid_v7(),
  filing_id uuid not null references core.rule_filings on delete cascade,
  code text not null references core.rule_codes,
  cite text not null,                            -- 'WAC 16-104-005', 'WAC 173-167'
  action text not null check (action in ('adds', 'amends', 'repeals', 'mentions')),
  caption text,
  unique (filing_id, code, cite, action)
);
create index rule_filing_sections_cite on core.rule_filing_sections (code, cite text_pattern_ops);

-- The statutes a filing names as its authority or as the law it implements. statute_node_id is
-- the stored statute node with that cite, when there is one at ingest.
create table core.rule_filing_statutes (
  id uuid primary key default uuid_v7(),
  filing_id uuid not null references core.rule_filings on delete cascade,
  jurisdiction_id text not null references core.jurisdictions,
  cite text not null,                            -- 'RCW 17.24.011', 'RCW 17.24'
  kind text not null check (kind in ('authority', 'implements')),
  statute_node_id uuid references core.statute_nodes on delete set null,
  unique (filing_id, cite, kind)
);
create index rule_filing_statutes_cite on core.rule_filing_statutes (jurisdiction_id, cite);
create index rule_filing_statutes_node on core.rule_filing_statutes (statute_node_id);

-- The bills a filing names, linked only on a certain match: 'session_law' matched the session
-- law chapter to the bill's own session law or final action; 'number_and_session' matched the
-- bill number in the session the filing's own words give.
create table core.rule_filing_bills (
  id uuid primary key default uuid_v7(),
  filing_id uuid not null references core.rule_filings on delete cascade,
  bill_id uuid not null references core.bills on delete cascade,
  cited text not null,                           -- 'SHB 2088 (chapter 18, Laws of 2026)'
  how text not null check (how in ('session_law', 'number_and_session')),
  unique (filing_id, bill_id)
);
create index rule_filing_bills_bill on core.rule_filing_bills (bill_id);

-- A proposal's hearings: the date, the start time, the place, and a meeting link.
create table core.rule_hearings (
  id uuid primary key default uuid_v7(),
  filing_id uuid not null references core.rule_filings on delete cascade,
  ordinal smallint not null check (ordinal >= 1),
  held_on date not null,
  starts_at time,
  place text,
  link text,
  unique (filing_id, ordinal)
);
create index rule_hearings_held on core.rule_hearings (held_on);

-- The statutes one code section names: its statutory authority, or a cite in its text.
create table core.rule_statute_refs (
  id uuid primary key default uuid_v7(),
  code text not null references core.rule_codes,
  cite text not null,                            -- 'WAC 16-104-150'
  statute_jurisdiction_id text not null references core.jurisdictions,
  statute_cite text not null,                    -- 'RCW 69.25'
  kind text not null check (kind in ('authority', 'cites')),
  unique (code, cite, statute_cite, kind)
);
create index rule_statute_refs_statute on core.rule_statute_refs (statute_jurisdiction_id, statute_cite);

-- Rule events, written only by core.record_rule_event(), which skips a repeat of the same
-- (jurisdiction, type, subject, dedupe_key). Backfill runs write none (rule 5).
create table core.rule_events (
  id bigint generated always as identity primary key,
  jurisdiction_id text not null references core.jurisdictions,
  type text not null check (type in (
    'filing.published', 'filing.changed', 'hearing.scheduled',
    'section.added', 'section.changed', 'section.repealed')),
  subject text not null,                         -- '26-24-057', 'WAC 16-104-150'
  dedupe_key text not null,
  filing_id uuid references core.rule_filings on delete set null,
  rulemaking_id uuid references core.rulemakings on delete set null,
  occurred_on date,
  detected_at timestamptz not null default now(),
  payload jsonb not null,
  run_id bigint not null references ingest.runs,
  unique (jurisdiction_id, type, subject, dedupe_key)
);
create index rule_events_detected on core.rule_events (detected_at desc);
create index rule_events_filing on core.rule_events (filing_id);
create index rule_events_rulemaking on core.rule_events (rulemaking_id);
create index rule_events_run on core.rule_events (run_id);

-- Write a rule event only when its key is new. Returns the event id, or null for a repeat.
create or replace function core.record_rule_event(
  p_jurisdiction_id text, p_type text, p_subject text, p_dedupe_key text, p_occurred_on date,
  p_payload jsonb, p_run_id bigint, p_filing_id uuid, p_rulemaking_id uuid)
returns bigint language plpgsql as $$
declare v_id bigint;
begin
  insert into core.rule_events (jurisdiction_id, type, subject, dedupe_key, filing_id,
                                rulemaking_id, occurred_on, payload, run_id)
  values (p_jurisdiction_id, p_type, p_subject, p_dedupe_key, p_filing_id, p_rulemaking_id,
          p_occurred_on, p_payload, p_run_id)
  on conflict do nothing
  returning id into v_id;
  return v_id;
end $$;

-- The same grants as schema.sql's "on all tables in schema core", in the same order (decision 0251).
revoke all on core.rule_codes, core.rule_nodes, core.rule_texts, core.agencies, core.rulemakings,
  core.rule_filings, core.rule_filing_sections, core.rule_filing_statutes, core.rule_filing_bills,
  core.rule_hearings, core.rule_statute_refs, core.rule_events
  from kestrel_normalizer, kestrel_ingest, kestrel_ml, kestrel_web;
grant select, insert, update, delete on core.rule_codes, core.rule_nodes, core.rule_texts,
  core.agencies, core.rulemakings, core.rule_filings, core.rule_filing_sections,
  core.rule_filing_statutes, core.rule_filing_bills, core.rule_hearings, core.rule_statute_refs,
  core.rule_events to kestrel_normalizer;
grant select on core.rule_codes, core.rule_nodes, core.rule_texts, core.agencies,
  core.rulemakings, core.rule_filings, core.rule_filing_sections, core.rule_filing_statutes,
  core.rule_filing_bills, core.rule_hearings, core.rule_statute_refs, core.rule_events
  to kestrel_ingest, kestrel_ml, kestrel_web;
grant execute on function core.record_rule_event(text, text, text, text, date, jsonb, bigint, uuid, uuid)
  to kestrel_normalizer;
-- schema.sql's "on all sequences in schema core", in the same order (default privileges would
-- add kestrel_web).
revoke all on sequence core.rule_events_id_seq from kestrel_normalizer, kestrel_ingest, kestrel_web;
grant usage on sequence core.rule_events_id_seq to kestrel_normalizer, kestrel_ingest;
