-- Alembic revision k957_lobby_rollup_state (K-957, decision 0859).

-- Every statement here takes its lock briefly: fail after 10 seconds waiting rather than queue
-- the loaders and the pages behind it.
set local lock_timeout = '10s';

-- One digest per organization and per filer: an order-free sum of hashes over every input row
-- that can change that key's rollup rows, with the row count and the rollup's code version. The
-- rollup recomputes only the keys whose digest moved, and writes a key's digest in the same
-- transaction as its rows, so a run stopped half way resumes where it stopped.
create table core.lobby_rollup_digests (
  kind text not null check (kind in ('org', 'filer')),
  key text not null,                             -- a core.orgs id, or a filer_key
  digest bytea not null,
  primary key (kind, key)
);

-- Other states' reports go to core.lobby_reports too. A loader that is not the PDC's names its
-- filer's page key here ('or-123'); null means 'pdc-' || filer_pdc_id. Nullable with no default,
-- so adding it rewrites no row.
alter table core.lobby_reports add column filer_key text;

-- A state other than Washington is rolled up from its reports by calendar year.
alter table core.lobby_org_periods drop constraint lobby_org_periods_basis_check;
alter table core.lobby_org_periods add constraint lobby_org_periods_basis_check
  check (basis in ('lda-expenses', 'lda-income', 'pdc-l2', 'state-reports')) not valid;
alter table core.lobby_org_periods validate constraint lobby_org_periods_basis_check;

-- The same grants as schema.sql's "on all tables in schema core", in the same order, so the
-- schema drift check sees identical ACLs.
revoke all on core.lobby_rollup_digests from kestrel_normalizer, kestrel_ingest, kestrel_ml, kestrel_web;
grant select, insert, update, delete on core.lobby_rollup_digests to kestrel_normalizer;
grant select on core.lobby_rollup_digests to kestrel_ingest, kestrel_ml, kestrel_web;
