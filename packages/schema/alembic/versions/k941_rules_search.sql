-- The filing-list order used by the rules pages (K-941, decision 0842): new filings newest
-- first by filed date, then published date, then document number, with undated filings last.
set local lock_timeout = '10s';
set local statement_timeout = '10min';

create index rule_filings_filed_order on core.rule_filings
  (jurisdiction_id, filed_on desc nulls last, published_on desc nulls last, document_number desc);
