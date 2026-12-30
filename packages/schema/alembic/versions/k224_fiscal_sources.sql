-- Alembic revision k224_fiscal_sources: fiscal notes from every legislature's fiscal office
-- (K-224, docs/decisions/0301-fiscal-notes-every-legislature.md). The table is small and only
-- the fiscal note runner writes it; the lock waits for that runner's transactions.
set local lock_timeout = '15min';
set local statement_timeout = '20min';

alter table core.fiscal_note_packages
  alter column published_on drop not null,
  drop constraint fiscal_note_packages_status_check,
  add constraint fiscal_note_packages_status_check
    check (status in ('partial', 'final', 'revised', 'published')),
  drop constraint fiscal_note_packages_parse_status_check,
  add constraint fiscal_note_packages_parse_status_check
    check (parse_status in ('pending', 'parsed', 'needs_review', 'failed', 'link_only')),
  add column source text not null default 'wa-ofm'
    check (source in ('wa-ofm', 'tx-lbb', 'ut-lfa', 'wy-lso', 'me-ofpr', 'us-cbo')),
  add column source_key text;
create unique index fiscal_note_packages_source_key
  on core.fiscal_note_packages (source, source_key) where source_key is not null;

-- Ids for packages from sources other than OFM, far above OFM's own packageIds (about 78,000).
create sequence core.fiscal_note_package_ids as integer start with 1000000000;
-- The same grants as schema.sql's "on all sequences in schema core", in the same order, so the
-- schema drift check sees identical ACLs (default privileges would add kestrel_web).
revoke all on sequence core.fiscal_note_package_ids from kestrel_normalizer, kestrel_ingest, kestrel_web;
grant usage on sequence core.fiscal_note_package_ids to kestrel_normalizer, kestrel_ingest;
