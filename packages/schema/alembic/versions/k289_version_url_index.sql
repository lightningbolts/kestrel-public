-- Alembic revision k289_version_url_index: an index on core.bill_versions (url) (K-289, decision
-- 0367). Before a fetch_text job fetches a version's file, the job worker and the text fleet look
-- for another version with text read from the same URL, and publish that text instead. Without
-- the index each lookup reads the whole table. A hash index: the lookup is by equality only, and a
-- btree entry fails over about 2,700 bytes, which a URL can pass. The URL is set when the version
-- is written and seldom changes, so writing a version's text stays a heap-only update.
-- The build holds a share lock on core.bill_versions, which ingest writes, so it waits for a
-- lock and builds with room to spare (decision 0063).
set local lock_timeout = '15min';
set local statement_timeout = '20min';
create index bill_versions_url on core.bill_versions using hash (url);
