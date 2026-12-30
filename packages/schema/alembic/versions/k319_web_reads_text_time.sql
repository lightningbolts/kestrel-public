-- Alembic revision k319_web_reads_text_time (K-319, decision 0392). The bill text panel's source
-- line says when Kestrel fetched the version's document from the official site: the newest
-- `bill-text` payload stored at the version's address. The web role reads only the four columns
-- that answer that, through the raw_objects_url index, and nothing else in ingest.raw_objects.
grant select (url, source, fetched_at, http_status) on ingest.raw_objects to kestrel_web;
