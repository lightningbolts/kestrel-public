-- Alembic revision k1237_person_bill_ids (K-1237; see the .py file and decision 1004).

-- A plain build takes a SHARE lock: page reads go on, and the normalizer's writes to this table wait
-- until it ends. The waits match decision 0063: a loader may hold the table for minutes.
set local lock_timeout = '15min';
set local statement_timeout = '30min';

create index bill_sponsors_person_bill_ids on core.bill_sponsors (person_id, bill_id)
  where removed_on is null and person_id is not null;
