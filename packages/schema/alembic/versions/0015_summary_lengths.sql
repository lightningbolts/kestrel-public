-- The foreign key below takes a share row exclusive lock on core.bill_versions, which the ingest
-- jobs write nearly all the time. Wait out their transactions (decision 0063).
set local lock_timeout = '15min';
set local statement_timeout = '20min';

-- Summary lengths (K-61, decision 0072): a one-sentence summary (for sharing), a 100-word summary
-- (for client reports and emails), and a legal detail (sections, statutes, definitions, effective
-- dates, penalties) of one version, from one model call, written by the summarize_detail job.
-- A length the model did not give is null; a row has at least one.
create table core.summary_lengths (
  version_id uuid not null references core.bill_versions on delete cascade,
  prompt_version text not null,
  model text not null,
  one_sentence text check (char_length(one_sentence) between 1 and 280),
  hundred_words text check (char_length(hundred_words) > 0),
  legal jsonb check (jsonb_typeof(legal) = 'object'),
  input_chars integer not null check (input_chars >= 0),
  text_chars integer not null check (text_chars >= input_chars),
  created_at timestamptz not null default now(),
  primary key (version_id, prompt_version),
  check (one_sentence is not null or hundred_words is not null or legal is not null)
);
create index summary_lengths_created on core.summary_lengths (created_at); -- the daily budget

-- The same grants as schema.sql's "on all tables in schema core", in the same order, so the
-- schema drift check sees identical ACLs (default privileges would list them in another order).
revoke all on core.summary_lengths from kestrel_normalizer, kestrel_ingest, kestrel_ml, kestrel_web;
grant select, insert, update, delete on core.summary_lengths to kestrel_normalizer;
grant select on core.summary_lengths to kestrel_ingest, kestrel_ml, kestrel_web;
