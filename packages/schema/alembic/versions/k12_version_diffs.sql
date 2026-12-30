-- Alembic revision k12_version_diffs: precomputed version diffs for the bill page (K-12).
create table core.bill_version_diffs (
  from_version_id uuid not null references core.bill_versions on delete cascade,
  to_version_id uuid not null references core.bill_versions on delete cascade,
  diff_version text not null,                    -- kestrel_ingest.text.diff.DIFF_VERSION
  words_added integer not null,
  words_removed integer not null,
  hunks jsonb not null,                          -- changes with context, and page and line in each version
  created_at timestamptz not null default now(),
  primary key (from_version_id, to_version_id),
  check (from_version_id <> to_version_id)
);
create index bill_version_diffs_to on core.bill_version_diffs (to_version_id);
-- The same grants as schema.sql's "on all tables in schema core", in the same order, so the
-- schema drift check sees identical ACLs (default privileges would list them in another order).
revoke all on core.bill_version_diffs from kestrel_normalizer, kestrel_ingest, kestrel_ml, kestrel_web;
grant select, insert, update, delete on core.bill_version_diffs to kestrel_normalizer;
grant select on core.bill_version_diffs to kestrel_ingest, kestrel_ml, kestrel_web;
