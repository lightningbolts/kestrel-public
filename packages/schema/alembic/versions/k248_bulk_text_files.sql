-- Alembic revision k248_bulk_text_files: each bulk text file's listed time and size (decision
-- 0323; see the .py file). A new, empty table.
set local lock_timeout = '1min';

create table ingest.bulk_text_files (
  source text not null,                          -- 'tx-tlo-text', 'il-ilga-text'
  path text not null,                            -- the file's URL at the source
  marker text not null,                          -- its listed time and size when last read
  seen_at timestamptz not null default now(),
  primary key (source, path)
);

-- The same grants as schema.sql's "on all tables in schema ingest", so the schema drift check
-- sees identical ACLs.
revoke all on ingest.bulk_text_files from kestrel_ingest, kestrel_normalizer;
grant select, insert, update on ingest.bulk_text_files to kestrel_ingest, kestrel_normalizer;
