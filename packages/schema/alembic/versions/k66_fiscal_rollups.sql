-- The fiscal roll-up for a session (K-66, docs/decisions/0248-fiscal-rollup.md).
create table core.fiscal_rollups (
  session_id uuid not null references core.sessions on delete cascade,
  line text not null check (line in ('total', 'fund', 'agency', 'not_parsed', 'indeterminate', 'no_impact', 'no_note', 'outside')),
  biennium text not null default '',             -- '2025-27' on total, fund, and agency lines; '' on the counts
  label text not null default '',                -- the fund (account as printed) or the agency; '' otherwise
  amount bigint,                                 -- whole dollars; null on a line that only counts
  note_count integer not null,
  bill_count integer not null,
  notes text[] not null,                         -- '<packageId>:<page>', or '<packageId>' for a package with no notes
  bill_ids uuid[] not null,
  computed_at timestamptz not null,
  primary key (session_id, line, biennium, label)
);

-- The same grants as schema.sql's "on all tables in schema core", in the same order, so the
-- schema drift check sees identical ACLs (default privileges would list them in another order).
revoke all on core.fiscal_rollups from kestrel_normalizer, kestrel_ingest, kestrel_ml, kestrel_web;
grant select, insert, update, delete on core.fiscal_rollups to kestrel_normalizer;
grant select on core.fiscal_rollups to kestrel_ingest, kestrel_ml, kestrel_web;
