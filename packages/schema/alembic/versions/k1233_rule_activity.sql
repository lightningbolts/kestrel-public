-- Alembic revision k1233_rule_activity (K-1233; see the .py file).

-- The register filings that add, amend, or repeal each part of a rule code, for every section and
-- every part above it (K-1233, decision 1001, rule 25). A filing that changes two sections of one
-- chapter counts once for the chapter; a filing that only mentions a section is not counted.
-- The row with an empty cite counts the whole code's filings, each once. Rebuilt by every rules run
-- after its filings and nodes. A part with no row has no such filing.
-- No foreign keys: the table is derived, and a key here waits for a lock that long loads hold
-- (decision 0686).
create table core.rule_activity (
  code text not null,
  cite text not null,
  filings integer not null check (filings > 0),
  last_filed_on date,
  computed_at timestamptz not null default now(),
  primary key (code, cite)
);

-- The same grants as schema.sql's "on all tables in schema core", in the same order, so the
-- schema drift check sees the same privileges (decision 0251).
revoke all on core.rule_activity from kestrel_normalizer, kestrel_ingest, kestrel_ml, kestrel_web;
grant select, insert, update, delete on core.rule_activity to kestrel_normalizer;
grant select on core.rule_activity to kestrel_ingest, kestrel_ml, kestrel_web;

-- No fill here: `python -m kestrel_ingest.rules counts` writes the rows after the deploy, and every
-- rules run keeps them current.
