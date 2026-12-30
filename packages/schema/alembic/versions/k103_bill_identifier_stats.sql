-- Alembic revision k103_bill_identifier_stats: statistics for the bill-number search expression (decision 0154; see
-- the .py file).
-- Analyze waits out the normalizer's writes to core.bills and samples about 500,000 rows.
set local lock_timeout = '15min';
set local statement_timeout = '30min';
create statistics core.bills_identifier_compact_stats on (upper(replace(identifier, ' ', '')))
  from core.bills;
analyze core.bills;
