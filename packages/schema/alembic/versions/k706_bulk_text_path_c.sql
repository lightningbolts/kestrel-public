-- Alembic revision k706_bulk_text_path_c (K-706, decision 0687; see the .py file).

-- The paths of one source in byte order ("C"), so the paths that start with a prefix are one
-- index range, also under a generic plan; under en_US no range is a prefix. The bulk text runs
-- read a folder's markers this way (text.bulk.SEEN_RANGE).
-- The build holds a share lock on ingest.bulk_text_files, which the bulk text runs write. The
-- table holds one row per remembered file (a few hundred thousand), so the build is short; a
-- short lock_timeout gives up instead of making those writes queue behind a long wait
-- (decisions 0063 and 0686).
set local lock_timeout = '10s';
set local statement_timeout = '5min';
create index bulk_text_files_path_c on ingest.bulk_text_files (source, path collate "C");
