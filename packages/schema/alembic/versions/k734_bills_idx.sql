-- Alembic revision k734_bills_idx (K-734; see the .py file and decision 0710).

-- One table per revision, so its write lock is released when this revision commits. Alembic runs
-- in a transaction, so plain `create index`; the waits match decision 0063 and k440_web_reads.
set local lock_timeout = '15min';
set local statement_timeout = '30min';

-- A source bill-type filter (such as HB) for find_bills and count_bills, in latest-action order.
create index bills_type_latest on core.bills
  (bill_type, coalesce(last_action_on, '-infinity'::date) desc, identifier, id)
  where removed_at is null;
