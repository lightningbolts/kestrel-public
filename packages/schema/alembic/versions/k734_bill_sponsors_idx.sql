-- Alembic revision k734_bill_sponsors_idx (K-734; see the .py file and decision 0710).

set local lock_timeout = '15min';
set local statement_timeout = '30min';

-- A committee's sponsored bills, for the lookup tools' committee filter and grouping.
create index bill_sponsors_committee on core.bill_sponsors (committee_id, bill_id)
  where committee_id is not null and removed_on is null;
