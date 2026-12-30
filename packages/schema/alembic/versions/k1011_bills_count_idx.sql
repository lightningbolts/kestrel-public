-- Alembic revision k1011_bills_count_idx (K-1011, decision 0888).

-- Alembic runs in a transaction, so plain `create index`, on its own so the write lock on
-- core.bills ends with this revision; the waits match decision 0063 and k734_bills_idx.
set local lock_timeout = '15min';
set local statement_timeout = '30min';

-- The total of a list chosen by dates, read from the index alone. The plain column, not the
-- coalesce of bills_list_latest: Postgres reads the bills themselves for an expression.
create index bills_count_by_date on core.bills (last_action_on, jurisdiction_id)
  where removed_at is null and not coalesce(classification && array['appointment'], false);
