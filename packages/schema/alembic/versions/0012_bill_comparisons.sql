-- The index below takes a share lock on ingest.jobs, which every worker writes. Wait out their
-- transactions (decision 0063).
set local lock_timeout = '15min';
set local statement_timeout = '20min';

-- Comparisons of bills across legislatures (K-58, decision 0069): one machine-written synthesis
-- of how 2 to 6 bills differ, per set of bills, prompt version, and inputs. set_key is the bill
-- ids in sorted order joined by commas; inputs lists, per bill, which stored summary the model
-- read; inputs_key is the SHA-256 of that list, so new summaries make a new row.
create table core.bill_comparisons (
  id uuid primary key default uuid_v7(),
  set_key text not null,
  bill_ids uuid[] not null check (cardinality(bill_ids) between 2 and 6),
  inputs jsonb not null check (jsonb_typeof(inputs) = 'array'),
  inputs_key text not null,
  prompt_version text not null,
  model text not null,
  body jsonb not null check (jsonb_typeof(body) = 'object'),
  created_at timestamptz not null default now(),
  unique (set_key, prompt_version, inputs_key)
);
create index bill_comparisons_created on core.bill_comparisons (created_at); -- the daily budget

-- Each user's comparison requests in the last day (the per-user daily limit, rule 18).
create index jobs_compare_requests on ingest.jobs ((payload ->> 'requested_by'), created_at)
  where kind = 'compare_bills';

-- The same grants as schema.sql's "on all tables in schema core", in the same order, so the
-- schema drift check sees identical ACLs (default privileges would list them in another order).
revoke all on core.bill_comparisons from kestrel_normalizer, kestrel_ingest, kestrel_ml, kestrel_web;
grant select, insert, update, delete on core.bill_comparisons to kestrel_normalizer;
grant select on core.bill_comparisons to kestrel_ingest, kestrel_ml, kestrel_web;
