-- Alembic revision k450_hearings_committee (K-450, decision 0506): a committee's hearings by start
-- time. The committee page (upcoming and past), the hearings page's committee filter and menu
-- (hearingMenus probes it once per committee), and the site search's hearings of the committees
-- found read this index. Before, each read every hearing of the legislature, or every hearing.
-- The build holds a share lock on core.hearings, which ingest writes, so it waits for the lock and
-- builds with room to spare (decision 0063).
set local lock_timeout = '15min';
set local statement_timeout = '30min';
create index hearings_committee on core.hearings (committee_id, starts_at) where removed_at is null;
