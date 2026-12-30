-- Alembic revision k477_fiscal_offices: fiscal note links for North Carolina, South Carolina,
-- Virginia and Wisconsin (K-477, docs/decisions/0529-fiscal-note-links-nc-sc-va-wi.md).
set local lock_timeout = '15min';
set local statement_timeout = '20min';

alter table core.fiscal_note_packages
  drop constraint fiscal_note_packages_source_check,
  add constraint fiscal_note_packages_source_check
    check (source in ('wa-ofm', 'tx-lbb', 'ut-lfa', 'wy-lso', 'me-ofpr', 'us-cbo', 'md-dls', 'nj-ols',
      'pa-approp', 'ia-lsa', 'la-lfo', 'ne-lfo', 'ky-lrc', 'ks-dob', 'de-cg', 'id-sop', 'nm-lfc', 'mo-oversight',
      'ct-ofa', 'il-agency', 'mi-hfa', 'mi-sfa', 'oh-lsc',
      'nc-frd', 'sc-rfa', 'va-dpb', 'wi-lrb'));
