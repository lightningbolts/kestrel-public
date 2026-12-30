-- K-385: the bill text search index (decision 0448; see the .py file).

-- The full-text index of every live bill version's text (decision 0448). No text is stored: each
-- row is one chunk of a version's text in R2 (core.bill_versions.text_object_key) as a tsvector,
-- with positions, so a quoted phrase matches. A chunk is at most 4,000 words, under Postgres's
-- position limit (16,383) and far under the 1 MB tsvector limit, and repeats the last 40 words
-- of the chunk before it, so a phrase across the cut still matches. kestrel_ingest.text.
-- search_index writes it (the normalizer, rule 2). The bill, its session and stage, the
-- version's date and ordinal, and whether it is the bill's newest version with text are copied
-- here, so a search filters and orders its candidates from this table alone; the row stays
-- narrow (the tsvector is stored out of line) because a common word reads every matching row.
create table core.bill_text_search (
  version_id uuid not null references core.bill_versions on delete cascade,
  chunk smallint not null check (chunk >= 0),
  bill_id uuid not null references core.bills on delete cascade,
  session_id uuid not null,                      -- the bill's, copied (it names the legislature)
  stage text not null,                           -- the bill's, copied; the bills_text_search trigger keeps it
  version_date date,
  ordinal smallint not null,
  latest boolean not null,                       -- the bill's newest version with text (decision 0392 order)
  text_sha256 bytea not null,                    -- the indexed text's hash: the same text is not read again
  chunker smallint not null,                     -- kestrel_ingest.text.search_index.CHUNKER
  char_start integer not null,                   -- the chunk's range in the clean text
  char_end integer not null check (char_end > char_start),
  doc tsvector compression lz4 not null,         -- to_tsvector('english', the chunk)
  indexed_at timestamptz not null default now(),
  primary key (version_id, chunk)
) with (toast_tuple_target = 128);
create index bill_text_search_doc on core.bill_text_search using gin (doc);
create index bill_text_search_bill on core.bill_text_search (bill_id);

-- Keeps the text index from showing a version's old or removed text (decision 0448): a version
-- that is removed, loses its text, gets a new text or moves to another bill drops its rows at
-- once, and each change queues an index_text job for the bill, which indexes the new text and
-- moves the bill's "latest" flag. The job key names the version's state, so a change never
-- waits behind a job already running for an older state.
create function core.bill_text_search_follow() returns trigger
language plpgsql as $$
declare
  v core.bill_versions;
begin
  if tg_op = 'DELETE' then
    v := old;
  else
    v := new;
  end if;
  if tg_op = 'UPDATE' and (new.removed_at is not null or new.text_sha256 is null
      or new.text_sha256 is distinct from old.text_sha256 or new.bill_id <> old.bill_id) then
    delete from core.bill_text_search where version_id = new.id;
  end if;
  if tg_op = 'UPDATE' and new.bill_id <> old.bill_id then
    insert into ingest.jobs (kind, payload, dedupe_key, priority)
    values ('index_text', jsonb_build_object('bill_id', old.bill_id),
            'index_text:' || old.bill_id || ':' || old.id || ':moved', 7)
    on conflict do nothing;
  end if;
  insert into ingest.jobs (kind, payload, dedupe_key, priority)
  values ('index_text', jsonb_build_object('bill_id', v.bill_id),
          'index_text:' || v.bill_id || ':' || v.id || ':'
            || coalesce(encode(v.text_sha256, 'hex'), 'none') || ':'
            || case when tg_op = 'DELETE' then 'deleted'
                    when v.removed_at is null then 'live' else 'removed' end, 7)
  on conflict do nothing;
  return null;
end
$$;
create trigger bill_versions_text_search_insert after insert on core.bill_versions
  for each row when (new.text_sha256 is not null and new.removed_at is null)
  execute function core.bill_text_search_follow();
create trigger bill_versions_text_search_update
  after update of text_sha256, removed_at, bill_id, version_label, ordinal, version_date
  on core.bill_versions
  for each row when (
    old.text_sha256 is distinct from new.text_sha256
    or old.removed_at is distinct from new.removed_at
    or old.bill_id <> new.bill_id
    or (new.text_sha256 is not null and (old.version_label, old.ordinal, old.version_date)
        is distinct from (new.version_label, new.ordinal, new.version_date)))
  execute function core.bill_text_search_follow();
create trigger bill_versions_text_search_delete after delete on core.bill_versions
  for each row when (old.text_sha256 is not null)
  execute function core.bill_text_search_follow();

-- A bill's stage and session, copied into its text index rows, follow the bill; a removed bill
-- drops its rows, and a bill that comes back queues its index job (decision 0448).
create function core.bill_text_search_bill() returns trigger
language plpgsql as $$
begin
  if new.removed_at is not null then
    delete from core.bill_text_search where bill_id = new.id;
  elsif new.stage is distinct from old.stage or new.session_id is distinct from old.session_id then
    update core.bill_text_search set stage = new.stage, session_id = new.session_id
     where bill_id = new.id and (stage, session_id) is distinct from (new.stage, new.session_id);
  end if;
  if new.removed_at is distinct from old.removed_at then
    insert into ingest.jobs (kind, payload, dedupe_key, priority)
    values ('index_text', jsonb_build_object('bill_id', new.id),
            'index_text:' || new.id || ':bill:'
              || case when new.removed_at is null then 'live' else 'removed' end, 7)
    on conflict do nothing;
  end if;
  return null;
end
$$;
create trigger bills_text_search after update of stage, session_id, removed_at on core.bills
  for each row when (old.stage is distinct from new.stage or old.session_id is distinct from new.session_id
                     or old.removed_at is distinct from new.removed_at)
  execute function core.bill_text_search_bill();

-- The same grants as schema.sql's "on all tables in schema core", in the same order, so the
-- schema drift check sees identical ACLs (decision 0011's pattern).
revoke all on core.bill_text_search from kestrel_normalizer, kestrel_ingest, kestrel_ml, kestrel_web;
grant select, insert, update, delete on core.bill_text_search to kestrel_normalizer;
grant select on core.bill_text_search to kestrel_ingest, kestrel_ml, kestrel_web;
