-- Alembic revision 0019: the Census Bureau's Vintage 2025 population estimate by district (K-77).
-- docs/decisions/0084-census-population.md
set local lock_timeout = '15min';
set local statement_timeout = '20min';

-- The displayed figure: the estimate for population_estimate_date (July 1, 2025 for Vintage
-- 2025), summed from 2020 blocks. population stays the 2020 Census count, the baseline.
alter table core.districts
  add column population_estimate integer,
  add column population_estimate_date date,
  add column population_estimate_raw_object_id bigint references ingest.raw_objects;
