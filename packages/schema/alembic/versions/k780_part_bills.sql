-- Alembic revision k780_part_bills (K-780; see the .py file).

-- The bills under each large structural part, one row per part and bill (K-780, decision 0736,
-- rule 25). A part is stored when its links' ancestors name it at least 5,000 times; its page
-- counts and lists these rows instead of every link under it. Rebuilt with the link ancestors by
-- every links rebuild. A part with no rows reads its links live, so the page is right before the
-- first rebuild and for every small part. Removed bills stay in; the page joins core.bills.
-- No foreign keys: the table is derived from the links and rebuilt with them, and a key here
-- waits for a lock that hours-long load transactions hold (decision 0686).
create table core.statute_part_bills (
  jurisdiction_id text not null,
  cite text not null,
  bill_id uuid not null,
  primary key (jurisdiction_id, cite, bill_id)
);

-- The same grants as schema.sql's "on all tables in schema core", in the same order, so the
-- schema drift check sees the same privileges (decision 0251).
revoke all on core.statute_part_bills from kestrel_normalizer, kestrel_ingest, kestrel_ml, kestrel_web;
grant select, insert, update, delete on core.statute_part_bills to kestrel_normalizer;
grant select on core.statute_part_bills to kestrel_ingest, kestrel_ml, kestrel_web;

-- No fill here: `python -m kestrel_ingest.statutes links` writes the rows one jurisdiction at a
-- time after the deploy, and every load keeps them current (decision 0686).
