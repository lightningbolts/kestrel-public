-- Alembic revision k709_statute_child_counts (K-709; see the .py file and decision 0690).

-- Adding a column with a constant default is a catalog change in Postgres 17: no table rewrite and
-- no scan of core.statute_nodes (1.2 GB in production). It has no CHECK constraint, because
-- adding one would scan the whole table under the lock to validate it. It still needs a brief ACCESS EXCLUSIVE
-- lock, and while it waits for that lock every page read of the table queues behind it. So each
-- attempt waits at most 5 s for statute loads to let go, then steps aside for 10 s and tries again,
-- up to 30 times, instead of holding the law pages up behind one long wait (decision 0063).
-- No fill here (decision 0686): each statute load sets the counts at its finish, and
-- `python -m kestrel_ingest.statutes child-counts` fills codes already loaded, one jurisdiction
-- and one commit at a time. Until then the pages count live, as before.
set local lock_timeout = '5s';
set local statement_timeout = '10min';

do $$
begin
  for attempt in 1..30 loop
    begin
      alter table core.statute_nodes
        add column child_count integer not null default 0;
      return;
    exception when lock_not_available then
      raise notice 'core.statute_nodes is busy (attempt %); retrying in 10 s', attempt;
      perform pg_sleep(10);
    end;
  end loop;
  raise exception 'core.statute_nodes stayed locked; run the deploy again';
end
$$;
