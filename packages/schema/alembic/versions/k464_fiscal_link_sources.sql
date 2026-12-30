-- Alembic revision k464_fiscal_link_sources: fiscal note links from the Maryland and New Jersey
-- bill adapters (K-464, docs/decisions/0517-fiscal-note-links-from-bill-adapters.md).
set local lock_timeout = '15min';
set local statement_timeout = '20min';

alter table core.fiscal_note_packages
  drop constraint fiscal_note_packages_source_check,
  add constraint fiscal_note_packages_source_check
    check (source in ('wa-ofm', 'tx-lbb', 'ut-lfa', 'wy-lso', 'me-ofpr', 'us-cbo', 'md-dls', 'nj-ols'));
