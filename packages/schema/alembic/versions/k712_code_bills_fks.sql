-- Alembic revision k712_code_bills_fks (K-712; see the .py file and decision 0686).

-- Production still has the three foreign keys K-694's first version created; schema.sql and a
-- fresh database have none, so there each `drop constraint if exists` is a no-op.
-- Each drop takes a brief ACCESS EXCLUSIVE lock on core.statute_code_bills and on the table the
-- key references, which every page reads, and while it waits for that lock every read of the table
-- queues behind it. So each attempt drops all three keys in one statement and waits at most 3 s
-- for any lock; a failed attempt rolls back its subtransaction, which releases every lock it took,
-- then steps aside for 10 s and tries again, up to 30 times (decision 0063, as
-- k709_statute_child_counts does). No lock is held through a sleep.
-- The keys drop in this order, and each drop locks its referenced table as it runs, so core.bills,
-- which the most pages read, is locked last: a wait on core.jurisdictions or core.sessions
-- never holds core.bills.
set local lock_timeout = '3s';

do $$
begin
  for attempt in 1..30 loop
    begin
      alter table core.statute_code_bills
        drop constraint if exists statute_code_bills_jurisdiction_id_fkey,
        drop constraint if exists statute_code_bills_session_id_fkey,
        drop constraint if exists statute_code_bills_bill_id_fkey;
      return;
    exception when lock_not_available then
      raise notice 'a table under core.statute_code_bills is busy (attempt %); retrying in 10 s',
        attempt;
      perform pg_sleep(10);
    end;
  end loop;
  raise exception 'core.statute_code_bills or a table it references stayed locked; deploy again';
end
$$;
