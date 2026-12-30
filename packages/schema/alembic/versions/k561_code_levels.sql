-- Alembic revision k561_code_levels: deeper code levels, cross-references, and code activity
-- (K-561, docs/decisions/0602-us-code-and-code-activity.md). Washington's title, chapter, and
-- section rows already exist; the recursive update gives them their depth.
set local lock_timeout = '1min';

alter table core.statute_nodes
  drop constraint statute_nodes_level_check,
  add constraint statute_nodes_level_check check (level in (
    'title', 'subtitle', 'division', 'part', 'subpart', 'chapter', 'subchapter',
    'article', 'subdivision', 'section')),
  add column depth smallint not null default 0 check (depth >= 0),
  add column section_count integer not null default 0 check (section_count >= 0),
  add constraint statute_nodes_section_count_non_section
    check (level <> 'section' or section_count = 0);

-- Every stored node's depth from its title (0). At this revision only the RCW rows exist.
with recursive depths as (
  select jurisdiction_id, cite, 0 as depth
    from core.statute_nodes
   where parent_cite is null
  union all
  select n.jurisdiction_id, n.cite, d.depth + 1
    from core.statute_nodes n
    join depths d on d.jurisdiction_id = n.jurisdiction_id and d.cite = n.parent_cite
)
update core.statute_nodes n
   set depth = d.depth
  from depths d
 where n.jurisdiction_id = d.jurisdiction_id
   and n.cite = d.cite
   and n.depth <> d.depth;

-- The cites one stored section names (K-561). A section's references are replaced when its text
-- is read; the target may name a statute not stored yet. to_jurisdiction_id is the code a cite
-- belongs to, which is this jurisdiction's for every reference Kestrel parses today.
create table core.statute_references (
  id uuid primary key default uuid_v7(),
  jurisdiction_id text not null references core.jurisdictions,
  from_cite text not null,
  to_cite text not null,
  to_jurisdiction_id text not null references core.jurisdictions,
  kind text not null check (kind in ('cites', 'see_also')),
  first_seen_at timestamptz not null default now(),
  unique (jurisdiction_id, from_cite, to_cite)
);
create index statute_references_to on core.statute_references (to_jurisdiction_id, to_cite);

-- How many bills in a session change a node, for every section and every ancestor (K-561).
-- Rebuilt by the daily `statutes links` step after the links, in one transaction per
-- jurisdiction. A bill that changes two sections of one node counts once in bills.
create table core.statute_activity (
  jurisdiction_id text not null references core.jurisdictions,
  cite text not null,
  session_id uuid not null references core.sessions on delete cascade,
  bills integer not null check (bills >= 0),
  sections integer not null check (sections >= 0),
  last_action_on date,
  computed_at timestamptz not null default now(),
  primary key (jurisdiction_id, cite, session_id)
);

-- The same grants as schema.sql's "on all tables in schema core", in the same order, so the
-- schema drift check sees the same privileges (decision 0251).
revoke all on core.statute_references, core.statute_activity
  from kestrel_normalizer, kestrel_ingest, kestrel_ml, kestrel_web;
grant select, insert, update, delete on core.statute_references, core.statute_activity
  to kestrel_normalizer;
grant select on core.statute_references, core.statute_activity
  to kestrel_ingest, kestrel_ml, kestrel_web;

-- The U.S. Code is read once a week (decision 0602), beside the RCW's target.
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('us-code', 'ocd-jurisdiction/country:us/government', interval '8 days', false)
on conflict (adapter, jurisdiction_id) do nothing;
