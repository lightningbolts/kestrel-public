-- Alembic revision k694_code_bills (K-694; see the .py file).

-- Every bill that changes a jurisdiction's code, one row per bill (K-694, rule 25). The code's
-- page lists and counts these bills; counting every link at request time passed the 2 s statement
-- timeout on the largest codes (Minnesota, 362,000 links). Rebuilt with core.statute_activity
-- after the links, by the statute loader and the daily `statutes links` step.
-- No foreign keys: the table is derived from the links and rebuilt with them, the page joins
-- core.bills, and a key here waits for a lock that hours-long load transactions hold (decision 0686).
create table core.statute_code_bills (
  jurisdiction_id text not null,
  bill_id uuid not null,
  session_id uuid not null,
  computed_at timestamptz not null default now(),
  primary key (jurisdiction_id, bill_id)
);
create index statute_code_bills_session on core.statute_code_bills (jurisdiction_id, session_id);

-- The same grants as schema.sql's "on all tables in schema core", in the same order, so the
-- schema drift check sees the same privileges (decision 0251).
revoke all on core.statute_code_bills from kestrel_normalizer, kestrel_ingest, kestrel_ml, kestrel_web;
grant select, insert, update, delete on core.statute_code_bills to kestrel_normalizer;
grant select on core.statute_code_bills to kestrel_ingest, kestrel_ml, kestrel_web;

-- No fill here: one insert over every stored link (2.2 million) passed production's statement
-- timeout on 2026-12-09 and rolled back. `python -m kestrel_ingest.statutes code-bills` fills it
-- one jurisdiction at a time after the deploy, and every load keeps it current (decision 0686).
