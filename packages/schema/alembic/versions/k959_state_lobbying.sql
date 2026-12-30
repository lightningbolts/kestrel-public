-- Alembic revision k959_state_lobbying (K-959, decision 0861): the last of three. No
-- statement here makes a page wait: validating a check reads its table once while pages read it and
-- loaders write it.
set local lock_timeout = '10s';

-- One digest per place and key, and one per period. The stored digests (59,762 in production on
-- 2026-12-22) keep their values under an empty place, with no row rewritten; only the primary key
-- is built again. The next federal rollup turns each one that still holds into its federal digest
-- without recomputing its key, and deletes the rest. No page reads this table.
alter table core.lobby_rollup_digests
  add column jurisdiction_id text not null default '',
  drop constraint lobby_rollup_digests_kind_check,
  add constraint lobby_rollup_digests_kind_check check (kind in ('org', 'filer', 'period')),
  drop constraint lobby_rollup_digests_pkey,
  add primary key (jurisdiction_id, kind, key);

alter table core.lobby_org_periods validate constraint lobby_org_periods_range;
alter table core.lobby_filer_periods validate constraint lobby_filer_periods_range;
alter table core.lobby_jurisdiction_periods validate constraint lobby_jurisdiction_periods_range;

-- The rollup finds a place whose source was removed by the place's own cursor row, and until now
-- it kept one row for all places. Each place with stored rows gets its own, never checked, so a
-- place removed before its next rollup is still cleaned.
insert into ingest.cursors (adapter, jurisdiction_id, cursor, updated_at)
select 'lobby-rollups', p.jurisdiction_id, '{}', '-infinity'
from (select jurisdiction_id from core.lobby_jurisdiction_periods
      union select jurisdiction_id from core.lobby_org_periods
      union select jurisdiction_id from core.lobby_filer_periods) p
on conflict (adapter, jurisdiction_id) do nothing;
