-- Alembic revision 0018: district population from the 2020 Census (K-77).
-- docs/decisions/0084-census-population.md
set local lock_timeout = '15min';
set local statement_timeout = '20min';

-- The Census summary file each district's population came from (null while it has none).
alter table core.districts
  add column population_raw_object_id bigint references ingest.raw_objects;
