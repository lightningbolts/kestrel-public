-- Alembic revision k1063_removed_sponsors (K-1063; see the .py file and decision 0927).

-- The build reads the table once and blocks its writers for that long, never a reader. The index
-- holds only withdrawn sponsorships, a small part of the table.
set local lock_timeout = '15min';
set local statement_timeout = '30min';
set local maintenance_work_mem = '256MB';
create index bill_sponsors_person_removed on core.bill_sponsors (person_id)
  where removed_on is not null and person_id is not null;
