-- Alembic revision k976_bill_lobby_summary (K-976, decision 0873).

-- Every statement here takes its lock briefly: fail after 10 seconds waiting rather than queue
-- the loaders and the pages behind it.
set local lock_timeout = '10s';

-- One row per bill that lobbying reports name: what a bill's connections show of its lobbying, so
-- a page reads one row by key instead of every filing on the bill. Written by the rollup
-- (kestrel_ingest.lobbying.rollups) for the bills whose own rows changed. No foreign keys, like
-- the other rollup tables (decision 0686). The rollup's next run fills it.
create table core.lobby_bill_summaries (
  bill_id uuid primary key,
  jurisdiction_id text not null,
  orgs integer not null,
  firms integer not null,
  lobbyists integer not null,
  top_orgs jsonb not null default '[]',
  top_firms jsonb not null default '[]',
  top_lobbyists jsonb not null default '[]'
);

-- The few bills a legislature took back: the exact count of an organization's bills leaves them out
-- without looking up every bill it named.
create index bills_removed on core.bills (id) where removed_at is not null;

-- A digest per bill, beside those per organization, filer and period.
alter table core.lobby_rollup_digests
  drop constraint lobby_rollup_digests_kind_check,
  add constraint lobby_rollup_digests_kind_check
    check (kind in ('org', 'filer', 'period', 'bill'));

-- The same grants as schema.sql's "on all tables in schema core", in the same order, so the
-- schema drift check sees identical ACLs (default privileges would list them in another order).
revoke all on core.lobby_bill_summaries from kestrel_normalizer, kestrel_ingest, kestrel_ml, kestrel_web;
grant select, insert, update, delete on core.lobby_bill_summaries to kestrel_normalizer;
grant select on core.lobby_bill_summaries to kestrel_ingest, kestrel_ml, kestrel_web;
