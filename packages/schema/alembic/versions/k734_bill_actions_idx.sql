-- Alembic revision k734_bill_actions_idx (K-734; see the .py file and decision 0710).

set local lock_timeout = '15min';
set local statement_timeout = '30min';

-- A committee's bills, for the lookup tools' committee filter and grouping.
create index bill_actions_committee on core.bill_actions (committee_id, bill_id)
  where committee_id is not null and removed_at is null;
