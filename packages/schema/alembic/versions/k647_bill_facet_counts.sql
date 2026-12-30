-- Alembic revision k647_bill_facet_counts (K-647; see the .py file).

-- Each session's bills counted ahead of time by the bill list's cheap filters: origin chamber kind,
-- the bill's whole classification, and stage (K-647). Written only by kestrel_ml.dashboards with the
-- legislature's ml.bill_counts rows, in the same transaction. The bill list sums these rows for a
-- list filtered only by legislature, session, chamber, type, and stage: a type filter is an overlap
-- with the stored classification and the appointment rule (decision 0624) reads it too, so every
-- sum is the live count as of counted_at.
create table ml.bill_facet_counts (
  session_id uuid not null,                      -- core.sessions.id (no foreign key: ml rows are rebuilt from core)
  jurisdiction_id text not null,                 -- the session's legislature (core.jurisdictions.id)
  chamber text,                                  -- the origin chamber's kind ('lower', 'upper', 'unicameral', 'joint'); null with none
  classification text[] not null,                -- the bills' core.bills.classification, as stored
  stage text not null,                           -- the bills' core.bills.stage
  bills integer not null check (bills > 0),      -- live bills (removed_at null) with these values
  counted_at timestamptz not null,               -- when the count was read
  unique nulls not distinct (session_id, chamber, classification, stage)
);
create index bill_facet_counts_jurisdiction on ml.bill_facet_counts (jurisdiction_id);

-- The same grants as schema.sql's "on all tables in schema ml", in the same order, so the schema
-- drift check sees identical ACLs.
revoke all on ml.bill_facet_counts from kestrel_ml, kestrel_web;
grant select, insert, update, delete on ml.bill_facet_counts to kestrel_ml;
grant select on ml.bill_facet_counts to kestrel_web;
