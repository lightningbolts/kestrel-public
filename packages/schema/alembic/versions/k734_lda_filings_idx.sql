-- Alembic revision k734_lda_filings_idx (K-734; see the .py file and decision 0710).

set local lock_timeout = '15min';
set local statement_timeout = '30min';

-- The LDA filing behind a linked report, for its document link and filed amounts.
create index lda_filings_report_id on core.lda_filings (report_id) where report_id is not null;
