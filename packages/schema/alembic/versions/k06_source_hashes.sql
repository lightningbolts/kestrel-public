-- Alembic revision k06_source_hashes: each source's last snapshot hash for a bill (K-06).
alter table core.bill_source_ids add column content_hash bytea;
-- Every bill so far was last written by one source, so the bill's hash is that source's own.
update core.bill_source_ids s set content_hash = b.content_hash
  from core.bills b where b.id = s.bill_id;
