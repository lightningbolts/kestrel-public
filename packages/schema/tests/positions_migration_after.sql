-- K-88 migration check, part 2 (scripts/db/positions-migration-test.sh). Runs after Drizzle
-- migration 0010 on the rows of positions_migration_before.sql. Each check raises on failure.
\set QUIET on
do $$
declare r record;
begin
  -- One position per bill and client, however many lists track the bill (decision 0141).
  if (select count(*) from app.positions) <> 4 then
    raise exception 'FAIL M1: % positions moved, expected 4', (select count(*) from app.positions);
  end if;
  for r in
    select i.id::text as item, p.grade, p.client_id, p.set_by, p.set_at, p.bill_version_id, p.tags,
           p.workspace_id, p.notes
      from app.watchlist_items i
      join app.positions p on p.workspace_id = i.workspace_id and p.bill_id = i.bill_id
                          and p.client_id is not distinct from i.client_id
     where i.watchlist_id = '00000000-0000-7000-8000-000000000d01'
  loop
    if r.workspace_id <> '00000000-0000-7000-8000-0000000000e1' then
      raise exception 'FAIL M2: % moved to workspace %', r.item, r.workspace_id;
    end if;
    if r.tags <> '{}' then raise exception 'FAIL M3: % got tags %', r.item, r.tags; end if;
    case r.item
      when '00000000-0000-7000-8000-0000000010a1' then
        if r.grade <> 'support' or r.client_id is distinct from '00000000-0000-7000-8000-0000000000c1' then
          raise exception 'FAIL M4: support with a client became % for %', r.grade, r.client_id;
        end if;
        if r.bill_version_id is distinct from '00000000-0000-7000-8000-0000000000f2' then
          raise exception 'FAIL M5: the position applies to version %, not the newest', r.bill_version_id;
        end if;
      when '00000000-0000-7000-8000-0000000010a2' then
        -- Budget set support later than List set oppose: the newer grade wins, the older is noted.
        if r.grade <> 'support' or r.client_id is not null then
          raise exception 'FAIL M6: two lists disagreeing on a bill left %, not the newer support', r.grade;
        end if;
        if r.notes is distinct from 'Before graded positions, other lists held: List, Oppose (set 2026-01-05).' then
          raise exception 'FAIL M6b: the older grade was not kept in the notes: %', r.notes;
        end if;
      when '00000000-0000-7000-8000-0000000010a3' then
        if r.grade <> 'monitor' then raise exception 'FAIL M7: monitor became %', r.grade; end if;
        if r.notes is not null then raise exception 'FAIL M7b: lists that agree got notes %', r.notes; end if;
        if r.bill_version_id is not null then raise exception 'FAIL M8: a bill with no versions got one'; end if;
        if r.set_by <> '00000000-0000-7000-8000-000000000b0b' or r.set_at <> '2026-03-01 10:00+00' then
          raise exception 'FAIL M9: an unchanged position was set by % at %, not the newest item''s adder', r.set_by, r.set_at;
        end if;
      when '00000000-0000-7000-8000-0000000010a4' then
        if r.grade <> 'support_if_amended' then raise exception 'FAIL M10: amend became %', r.grade; end if;
        if r.set_by <> '00000000-0000-7000-8000-000000000b0b' or r.set_at <> '2026-02-01 09:00+00' then
          raise exception 'FAIL M11: a changed position was set by % at %, not its audit row', r.set_by, r.set_at;
        end if;
    end case;
  end loop;
  -- The deprecated column stays after 0010, with its check, so the previous web app still worked
  -- between the migration and the deploy (decision 0143). This check stops at 0010; Drizzle
  -- migration 0036 drops the column a release later (K-88b).
  if not exists (select 1 from information_schema.columns
                  where table_schema = 'app' and table_name = 'watchlist_items' and column_name = 'position')
     or not exists (select 1 from pg_constraint
                     where conname = 'watchlist_items_position_check'
                       and conrelid = 'app.watchlist_items'::regclass) then
    raise exception 'FAIL M12: app.watchlist_items.position or its check was dropped too early';
  end if;
  if not exists (select 1 from pg_class where oid = 'app.watchlist_items'::regclass and relforcerowsecurity)
     or not exists (select 1 from pg_class where oid = 'app.audit_log'::regclass and relforcerowsecurity)
     or not exists (select 1 from pg_class where oid = 'app.positions'::regclass and relforcerowsecurity) then
    raise exception 'FAIL M13: row-level security is not forced on watchlist_items, audit_log, and positions';
  end if;
end $$;
\echo 'positions migration check passed'
