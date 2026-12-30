-- Alembic revision 0022: text read by OCR from a scanned PDF (decision 0103).
set local lock_timeout = '15min';

-- True when the text came from OCR of page images, not from the document's own text.
alter table core.bill_versions add column text_from_ocr boolean not null default false;
