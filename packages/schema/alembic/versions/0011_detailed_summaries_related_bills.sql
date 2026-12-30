-- The foreign keys below take a share row exclusive lock on core.bills and core.bill_versions,
-- which the ingest jobs write nearly all the time. Wait out their transactions (decision 0063).
set local lock_timeout = '15min';
set local statement_timeout = '20min';

-- Detailed summaries (K-54, decision 0065): one structured machine summary per version and prompt
-- version, written by the summarize_detail job. body holds overview, changes, affected, money,
-- dates, and sections. input_chars is how much of the text the model read; text_chars the whole.
create table core.detailed_summaries (
  version_id uuid not null references core.bill_versions on delete cascade,
  prompt_version text not null,
  model text not null,
  body jsonb not null check (jsonb_typeof(body) = 'object'),
  input_chars integer not null check (input_chars >= 0),
  text_chars integer not null check (text_chars >= input_chars),
  created_at timestamptz not null default now(),
  primary key (version_id, prompt_version)
);
create index detailed_summaries_created on core.detailed_summaries (created_at); -- the daily budget

-- One MinHash signature per bill, of its newest version with text (decision 0065). bands are the
-- LSH band keys; two bills that share one are compared.
create table core.bill_minhash (
  bill_id uuid primary key references core.bills on delete cascade,
  version_id uuid not null references core.bill_versions on delete cascade,
  minhash_version text not null,                 -- kestrel_ingest.text.related.MINHASH_VERSION
  shingles integer not null check (shingles > 0),
  signature integer[] not null,
  bands bigint[] not null,
  created_at timestamptz not null default now()
);
create index bill_minhash_bands on core.bill_minhash using gin (bands);

-- Related bills by text similarity (decision 0065): up to 10 in the bill's own jurisdiction and
-- 10 in others, ranked within each group. similarity estimates the Jaccard overlap of the two
-- texts' 5-word shingles.
create table core.related_bills (
  bill_id uuid not null references core.bills on delete cascade,
  related_bill_id uuid not null references core.bills on delete cascade,
  same_jurisdiction boolean not null,
  rank smallint not null check (rank between 1 and 10),
  similarity real not null check (similarity > 0 and similarity <= 1),
  version_id uuid not null references core.bill_versions on delete cascade,
  related_version_id uuid not null references core.bill_versions on delete cascade,
  method text not null,                          -- MINHASH_VERSION
  computed_at timestamptz not null default now(),
  primary key (bill_id, related_bill_id),
  check (bill_id <> related_bill_id)
);
create index related_bills_related on core.related_bills (related_bill_id);

-- The same grants as schema.sql's "on all tables in schema core", in the same order, so the
-- schema drift check sees identical ACLs (default privileges would list them in another order).
revoke all on core.detailed_summaries, core.bill_minhash, core.related_bills
  from kestrel_normalizer, kestrel_ingest, kestrel_ml, kestrel_web;
grant select, insert, update, delete on core.detailed_summaries, core.bill_minhash, core.related_bills
  to kestrel_normalizer;
grant select on core.detailed_summaries, core.bill_minhash, core.related_bills
  to kestrel_ingest, kestrel_ml, kestrel_web;
