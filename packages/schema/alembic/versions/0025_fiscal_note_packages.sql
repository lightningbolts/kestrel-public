-- Alembic revision 0025: Washington fiscal note packages from OFM (K-94, decision 0112).
-- The foreign keys take a share row exclusive lock on core.bills, core.bill_versions,
-- ingest.raw_objects, and ingest.runs, which the ingest jobs write nearly all the time. Wait out
-- their transactions (decision 0063).
set local lock_timeout = '15min';
set local statement_timeout = '20min';

-- One row per OFM fiscal note package (K-94, decision 0112): one PDF holding the notes of every
-- agency that answered, at one point in time (Partial, Final, or Revised). OFM numbers each
-- package, and a package never changes once listed. changed_at moves only when content_hash
-- changes (rule 4); the hash covers the listed fields, not the parse.
create table core.fiscal_note_packages (
  package_id integer primary key,                -- OFM's packageId
  bill_id uuid not null references core.bills on delete cascade,
  version_id uuid references core.bill_versions on delete set null, -- null: a proposed substitute, or no stored version
  version_key text not null,                     -- the version costed, in document-name form: '1878-S.E'
  proposed boolean not null,                     -- a note on a proposed substitute
  amendment text,                                -- 'AMH CS H2077.1' for a note on an amendment
  status text not null check (status in ('partial', 'final', 'revised')),
  title text not null,
  published_on date not null,                    -- in Pacific time (rule 7)
  source_url text not null,                      -- the package PDF on fnspublic.ofm.wa.gov
  content_hash bytea not null,
  first_seen_at timestamptz not null default now(),
  changed_at timestamptz not null,
  removed_at timestamptz,                        -- left the OFM list
  parse_status text not null default 'pending' check (parse_status in ('pending', 'parsed', 'needs_review', 'failed')),
  parsed_at timestamptz,
  pdf_raw_object_id bigint references ingest.raw_objects,
  raw_object_id bigint references ingest.raw_objects,
  last_run_id bigint references ingest.runs
);
create index fiscal_note_packages_bill on core.fiscal_note_packages (bill_id, published_on desc, package_id desc);
create index fiscal_note_packages_due on core.fiscal_note_packages (package_id desc) where parse_status = 'pending';

-- The same grants as schema.sql's "on all tables in schema core", in the same order, so the
-- schema drift check sees identical ACLs (default privileges would list them in another order).
revoke all on core.fiscal_note_packages from kestrel_normalizer, kestrel_ingest, kestrel_ml, kestrel_web;
grant select, insert, update, delete on core.fiscal_note_packages to kestrel_normalizer;
grant select on core.fiscal_note_packages to kestrel_ingest, kestrel_ml, kestrel_web;

-- One agency note is one note in a package. No writer filled core.fiscal_notes before this
-- revision, so the new key replaces the old one.
alter table core.fiscal_notes drop constraint fiscal_notes_bill_id_version_id_agency_published_on_key;
alter table core.fiscal_notes
  add column package_id integer references core.fiscal_note_packages on delete cascade,
  add column page smallint,                      -- the note's first page in the package PDF
  add column agency_code text,                   -- OFM's agency number: '103', 'SDF'
  add column form text check (form in ('state', 'judicial', 'revenue', 'local')),
  add column impact text check (impact in ('none', 'indeterminate', 'estimated')),
  add unique (package_id, page);

-- Read once a day; two days without a good run is late (decision 0112).
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('wa-ofm-fiscal-notes', 'ocd-jurisdiction/country:us/state:wa/government', interval '2 days', false)
on conflict (adapter, jurisdiction_id) do nothing;
