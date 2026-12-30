-- Alembic revision k168_rcw_statutes: the RCW tree, statute history, and statute-to-bill links
-- (K-168, docs/decisions/0599-rcw-from-the-code-reviser.md). core.statutes holds no row yet,
-- so its new columns rewrite nothing.
set local lock_timeout = '1min';

alter table core.statutes
  add column history text,
  add column notes text,
  add column first_seen_at timestamptz not null default now(),
  add column raw_object_id bigint references ingest.raw_objects,
  add column last_run_id bigint references ingest.runs;

-- The browse tree: one row per title, chapter, and section the source lists.
create table core.statute_nodes (
  id uuid primary key default uuid_v7(),
  jurisdiction_id text not null references core.jurisdictions,
  cite text not null,
  level text not null check (level in ('title', 'chapter', 'section')),
  parent_cite text,
  sort_key text not null,
  heading text,
  source_url text not null,
  official_url text not null,
  source_stamp text,
  first_seen_at timestamptz not null default now(),
  changed_at timestamptz not null default now(),
  removed_at timestamptz,
  last_run_id bigint references ingest.runs,
  unique (jurisdiction_id, cite)
);
create index statute_nodes_children on core.statute_nodes (jurisdiction_id, parent_cite, sort_key);

-- The bill sections that change a statute (K-168). cite is the statute's ('RCW 49.46.020', or
-- 'RCW 49.46' for a section added to a chapter); it may name a statute not stored yet.
create table core.statute_bill_links (
  id uuid primary key default uuid_v7(),
  jurisdiction_id text not null references core.jurisdictions,
  cite text not null,
  kind text not null check (kind in ('amends', 'repeals', 'adds', 'recodifies')),
  bill_id uuid not null references core.bills on delete cascade,
  version_id uuid not null references core.bill_versions on delete cascade,
  section_id uuid not null references core.bill_version_sections on delete cascade,
  unique (section_id, cite, kind)
);
create index statute_bill_links_cite on core.statute_bill_links (jurisdiction_id, cite);
create index statute_bill_links_bill on core.statute_bill_links (bill_id);

-- The same grants as schema.sql's "on all tables in schema core", in the same order, so the
-- schema drift check sees the same privileges (decision 0251).
revoke all on core.statute_nodes, core.statute_bill_links
  from kestrel_normalizer, kestrel_ingest, kestrel_ml, kestrel_web;
grant select, insert, update, delete on core.statute_nodes, core.statute_bill_links to kestrel_normalizer;
grant select on core.statute_nodes, core.statute_bill_links to kestrel_ingest, kestrel_ml, kestrel_web;

-- The RCW is read once a week (decision 0599).
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('wa-rcw', 'ocd-jurisdiction/country:us/state:wa/government', interval '8 days', false)
on conflict (adapter, jurisdiction_id) do nothing;
