-- Alembic revision k756_link_ancestors (K-756; see the .py file and decision 0720).

-- The cite of every live node above the link's cite, from its parent up to its root. A structural
-- page then reads the links under it with one containment probe instead of walking its subtree
-- (declared here, then filled by the loader; no fill in the migration, decision 0686).
--
-- Adding a column with a constant default is a catalog change in Postgres 17: no table rewrite and
-- no scan of core.statute_bill_links (418 MB in production on 2026-12-09). It still needs a brief
-- ACCESS EXCLUSIVE lock, and while it waits every page read of the table queues behind it. Each
-- attempt waits at most 5 s for the statute loads to let go, then steps aside for 10 s and tries
-- again, up to 30 times (decision 0063).
set local lock_timeout = '5s';
set local statement_timeout = '10min';

do $$
begin
  for attempt in 1..30 loop
    begin
      alter table core.statute_bill_links
        add column ancestors text[] not null default '{}';
      return;
    exception when lock_not_available then
      raise notice 'core.statute_bill_links is busy (attempt %); retrying in 10 s', attempt;
      perform pg_sleep(10);
    end;
  end loop;
  raise exception 'core.statute_bill_links stayed locked; run the deploy again';
end
$$;

-- The GIN index serves `ancestors @> array[<cite>]` for a part's page. Alembic runs in a
-- transaction, so this is a plain `create index`, not `concurrently`: reads of the table go on and
-- writes wait for the build. The lock wait is capped at 10 s, so the migration fails (and is run
-- again) instead of queueing page reads behind a long wait (decision 0063). The statement timeout
-- covers the build on Small compute's throttled disk reads.
set local lock_timeout = '10s';
set local statement_timeout = '15min';

create index statute_bill_links_ancestors
  on core.statute_bill_links using gin (ancestors);
