-- Alembic revision k72_cited_summaries: cited summaries in English and Spanish (decision 0251; see
-- the .py file). The new columns have constant defaults, so no row is rewritten.
set local lock_timeout = '1min';

alter table core.summaries
  add column language text not null default 'en' check (language in ('en', 'es')),
  add column cited boolean not null default false,
  add constraint summaries_spanish_cited check (language = 'en' or cited);
alter table core.summaries
  drop constraint summaries_version_id_compare_to_version_id_style_prompt_ver_key,
  add constraint summaries_cache_key
    unique nulls not distinct (version_id, compare_to_version_id, style, language, prompt_version);

create table core.summary_sentences (
  summary_id uuid not null references core.summaries on delete cascade,
  ordinal smallint not null check (ordinal >= 1),
  body text not null check (char_length(body) between 1 and 600),
  first_line integer not null check (first_line >= 1),
  last_line integer not null,
  page_start smallint,
  line_start smallint,
  page_end smallint,
  line_end smallint,
  char_start integer not null check (char_start >= 0),
  char_end integer not null,
  primary key (summary_id, ordinal),
  check (last_line >= first_line and char_end > char_start),
  check ((page_start is null) = (line_start is null)
     and (line_start is null) = (page_end is null)
     and (page_end is null) = (line_end is null))
);

-- The same grants as schema.sql's "on all tables in schema core", in the same order, so the
-- schema drift check sees the same privileges (decision 0251).
revoke all on core.summary_sentences from kestrel_normalizer, kestrel_ingest, kestrel_ml, kestrel_web;
grant select, insert, update, delete on core.summary_sentences to kestrel_normalizer;
grant select on core.summary_sentences to kestrel_ingest, kestrel_ml, kestrel_web;
