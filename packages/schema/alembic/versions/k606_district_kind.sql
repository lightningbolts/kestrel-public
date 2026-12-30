-- Alembic revision k606_district_kind: mark New Hampshire House floterial districts (K-606).
-- docs/decisions/0634-nh-floterial-district-links.md
set local lock_timeout = '1min';

-- A floterial district overlaps base districts and elects its own members, so it has no Census
-- GEOID and takes no census blocks. 'base' is every TIGER district and the default for a row
-- written before this column.
alter table core.districts
  add column kind text not null default 'base' check (kind in ('base', 'floterial'));
