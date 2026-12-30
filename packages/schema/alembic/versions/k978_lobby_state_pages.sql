-- Alembic revision k978_lobby_state_pages (K-978, decision 0875).
set local lock_timeout = '10s';

-- The list of a state that reports ranges (Texas) or registrations (Illinois), in the order its
-- page shows (ORDER in apps/web/lib/data/lobbyingPublic.ts), so a page reads its own rows and not
-- the whole year's. Partial: Washington and Congress report exact amounts, are listed through
-- lobby_org_periods_rank, and pay nothing for these two. A plain build, as in every revision here
-- (decision 0614).
create index lobby_org_periods_range_rank on core.lobby_org_periods
  (jurisdiction_id, period_start, coalesce(spend, spend_low) desc nulls last,
   coalesce(spend, spend_high) desc nulls first, name, org_id)
  where jurisdiction_id <> 'ocd-jurisdiction/country:us/government'
    and jurisdiction_id <> 'ocd-jurisdiction/country:us/state:wa/government';
create index lobby_org_periods_filers_rank on core.lobby_org_periods
  (jurisdiction_id, period_start, filers desc, name, org_id)
  where jurisdiction_id <> 'ocd-jurisdiction/country:us/government'
    and jurisdiction_id <> 'ocd-jurisdiction/country:us/state:wa/government';

-- The positions an organization's reports state on the bill, written with its filings. Last: its
-- exclusive lock is held only for the change of the catalog.
alter table core.lobby_org_bills add column positions jsonb not null default '[]';
