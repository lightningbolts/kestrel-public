-- Alembic revision k959_report_columns (K-959, decision 0861): the second of three. The locks here
-- are exclusive and kept until the commit, so nothing after them reads a table's rows: the checks
-- are added `not valid`, and k959_state_lobbying validates them.
--
-- A page may read these tables together, in any order. One that holds the first while this holds the
-- second would deadlock, and Postgres ends the one that has waited deadlock_timeout (1 s), which may
-- be the page. So all four locks come first, each waiting at most 200 ms; an attempt that does not
-- get them lets go of all, and tries again 3 s later (as k756_link_ancestors).
set local lock_timeout = '200ms';

do $$
begin
  for attempt in 1..100 loop
    begin
      lock table core.lobby_reports, core.lobby_org_periods, core.lobby_filer_periods,
        core.lobby_jurisdiction_periods in access exclusive mode;
      return;
    exception when lock_not_available or deadlock_detected then
      raise notice 'the lobbying tables are busy (attempt %); retrying in 3 s', attempt;
      perform pg_sleep(3);
    end;
  end loop;
  raise exception 'the lobbying tables stayed locked; run the deploy again';
end
$$;

-- A sum that includes a pay range is a range. Nullable with no default: no row is rewritten, and
-- every federal and Washington row keeps nulls here.
alter table core.lobby_org_periods
  add column spend_low numeric(14, 2),
  add column spend_high numeric(14, 2),
  add column reports_no_amount integer,
  add constraint lobby_org_periods_range check (
    (spend is null or spend_low is null) and (spend_high is null or spend_low is not null))
    not valid;
alter table core.lobby_filer_periods
  add column compensation_low numeric(14, 2),
  add column compensation_high numeric(14, 2),
  add column reports_no_amount integer,
  add constraint lobby_filer_periods_range check (
    (compensation is null or compensation_low is null)
    and (compensation_high is null or compensation_low is not null)) not valid;
alter table core.lobby_jurisdiction_periods
  add column spend_low numeric(16, 2),
  add column spend_high numeric(16, 2),
  add column reports_no_amount integer,
  add constraint lobby_jurisdiction_periods_range check (
    (spend is null or spend_low is null) and (spend_high is null or spend_low is not null))
    not valid;

-- What the shared report shape lacked for more states. No default rewrites a row.
alter table core.lobby_reports
  add column compensation_low numeric(14, 2),
  add column compensation_high numeric(14, 2),
  add column filer_state_id text,
  add column client_state_id text,
  add column positions jsonb not null default '[]',
  add column passed_through boolean not null default false;
