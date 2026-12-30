-- Alembic revision k430_web_query_speed (K-430, decision 0500): three indexes for the web app's
-- slowest reads.
-- 1. A row's source time is the newest succeeded run of its adapter for its legislature or for
--    none (runAsOfSql in apps/web/lib/data/public.ts). Keyed by coalesce(jurisdiction_id, ''), so
--    each is the first entry of one index scan; runs_succeeded_finished made each a walk of the
--    adapter's runs of every legislature until one matched, for every row of a list.
-- 2. The home page's and a legislature's actions of the last week read the days they need; with
--    no index by date they read every action (the national list) or every bill of the
--    legislature.
-- 3. The hearings of every legislature in a window read the window; hearings_upcoming leads with
--    the legislature.
-- Each build holds a share lock on its table, which ingest writes, so it waits for the lock and
-- builds with room to spare (decision 0063).
set local lock_timeout = '15min';
set local statement_timeout = '30min';
create index runs_succeeded_jurisdiction on ingest.runs (adapter, (coalesce(jurisdiction_id, '')), finished_at desc)
  where status = 'succeeded';
create index bill_actions_acted_on on core.bill_actions (acted_on) where removed_at is null;
create index hearings_starts_at on core.hearings (starts_at) where removed_at is null;
