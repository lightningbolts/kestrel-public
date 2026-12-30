-- Load schema.sql into a fresh database, then run this file. For a realistic check, first run
-- tests/owner_setup.sql, which moves the row-level security helpers to an owner that is not a superuser
-- (a superuser skips row-level security and can hide bugs):
--   psql -v ON_ERROR_STOP=1 -f tests/owner_setup.sql
--   psql -v ON_ERROR_STOP=1 -f tests/schema_test.sql
-- Each check raises an exception on failure.
\set QUIET on
begin;

-- Fixtures (as the table owner) ---------------------------------------------
insert into core.jurisdictions values ('ocd-jurisdiction/country:us/state:wa/government','state','Washington','wa','53','America/Los_Angeles','Washington State Legislature',null);
insert into core.chambers values ('wa-lower','ocd-jurisdiction/country:us/state:wa/government','lower','House of Representatives','Representative',98,2);
insert into core.sessions (id,jurisdiction_id,identifier,name,kind,bill_numbering) values
  ('00000000-0000-7000-8000-000000000001','ocd-jurisdiction/country:us/state:wa/government','2025-2026','2025-26','biennium',true),
  ('00000000-0000-7000-8000-000000000002','ocd-jurisdiction/country:us/state:wa/government','2027-2028','2027-28','biennium',true);
insert into ingest.runs (id,adapter,kind,code_version) overriding system value values (1,'test','replay','t');

insert into core.bills (id,jurisdiction_id,session_id,bill_type,base_number,identifier,title,stage,content_hash,changed_at) values
  ('00000000-0000-7000-8000-0000000000b1','ocd-jurisdiction/country:us/state:wa/government','00000000-0000-7000-8000-000000000001','HB',1000,'HB 1000','A','introduced','\x00',now()),
  ('00000000-0000-7000-8000-0000000000b2','ocd-jurisdiction/country:us/state:wa/government','00000000-0000-7000-8000-000000000002','HB',1000,'HB 1000','B','introduced','\x00',now());

-- 1. Bill identity: same type and number in one biennium is refused ----------
do $$ begin
  begin
    insert into core.bills (jurisdiction_id,session_id,bill_type,base_number,identifier,title,stage,content_hash,changed_at)
    values ('ocd-jurisdiction/country:us/state:wa/government','00000000-0000-7000-8000-000000000001','HB',1000,'SHB 1000','dup','introduced','\x00',now());
    raise exception 'FAIL 1: duplicate bill accepted';
  exception when unique_violation then null; end;
end $$;

-- 2. Event dedupe works across partitions -------------------------------------
do $$ declare a bigint; b bigint; n int; begin
  a := core.record_event('00000000-0000-7000-8000-0000000000b1','action.added','h1',current_date,'{}',1);
  b := core.record_event('00000000-0000-7000-8000-0000000000b1','action.added','h1',current_date,'{}',1);
  select count(*) into n from core.bill_events;
  if a is null or b is not null or n <> 1 then raise exception 'FAIL 2: dedupe (a=%, b=%, n=%)', a, b, n; end if;
end $$;

-- 3. Two identical actions on one day are both kept --------------------------
insert into core.bill_actions (bill_id,ordinal,acted_on,description,action_hash,occurrence) values
  ('00000000-0000-7000-8000-0000000000b1',1,'2026-02-01','Amendment adopted','\x01',1),
  ('00000000-0000-7000-8000-0000000000b1',2,'2026-02-01','Amendment adopted','\x01',2);

-- 4. A person cannot hold two overlapping roles in one chamber ---------------
insert into core.people (id,full_name,sort_name) values ('00000000-0000-7000-8000-0000000000a1','A Moreno','Moreno, A');
insert into core.person_roles (person_id,chamber_id,party,start_date,end_date) values ('00000000-0000-7000-8000-0000000000a1','wa-lower','Democratic','2023-01-09','2027-01-11');
do $$ begin
  begin
    insert into core.person_roles (person_id,chamber_id,party,start_date) values ('00000000-0000-7000-8000-0000000000a1','wa-lower','Independent','2026-06-01');
    raise exception 'FAIL 4: overlapping role accepted';
  exception when exclusion_violation then null; end;
end $$;
insert into core.person_roles (person_id,chamber_id,party,start_date) values ('00000000-0000-7000-8000-0000000000a1','wa-lower','Independent','2027-01-11');

-- App fixtures: Alice owns firm W1 with clients C1 and C2. Bob owns W2. Gina is a guest of W1 for C1.
insert into app.users (id,auth_user_id,email) values
  ('00000000-0000-7000-8000-00000000a11c','u_a','alice@firm.test'),
  ('00000000-0000-7000-8000-000000000b0b','u_b','bob@other.test'),
  ('00000000-0000-7000-8000-00000000917a','u_g','gina@client.test');
insert into app.workspaces (id,slug,name,plan,created_by) values
  ('00000000-0000-7000-8000-0000000000e1','w1','Firm','firm','00000000-0000-7000-8000-00000000a11c'),
  ('00000000-0000-7000-8000-0000000000e2','w2','Other','team','00000000-0000-7000-8000-000000000b0b');
insert into app.clients (id,workspace_id,name) values
  ('00000000-0000-7000-8000-0000000000c1','00000000-0000-7000-8000-0000000000e1','Client One'),
  ('00000000-0000-7000-8000-0000000000c2','00000000-0000-7000-8000-0000000000e1','Client Two');
insert into app.memberships (user_id,workspace_id,role,client_id) values
  ('00000000-0000-7000-8000-00000000a11c','00000000-0000-7000-8000-0000000000e1','owner',null),
  ('00000000-0000-7000-8000-000000000b0b','00000000-0000-7000-8000-0000000000e2','owner',null),
  ('00000000-0000-7000-8000-00000000917a','00000000-0000-7000-8000-0000000000e1','guest','00000000-0000-7000-8000-0000000000c1');
insert into app.watchlists (id,workspace_id,client_id,name,created_by) values
  ('00000000-0000-7000-8000-000000000d01','00000000-0000-7000-8000-0000000000e1','00000000-0000-7000-8000-0000000000c1','C1 list','00000000-0000-7000-8000-00000000a11c'),
  ('00000000-0000-7000-8000-000000000d02','00000000-0000-7000-8000-0000000000e1','00000000-0000-7000-8000-0000000000c2','C2 list','00000000-0000-7000-8000-00000000a11c'),
  ('00000000-0000-7000-8000-000000000d03','00000000-0000-7000-8000-0000000000e2',null,'Bob list','00000000-0000-7000-8000-000000000b0b');
insert into app.watchlist_items (workspace_id,watchlist_id,bill_id,client_id,added_by) values
  ('00000000-0000-7000-8000-0000000000e1','00000000-0000-7000-8000-000000000d01','00000000-0000-7000-8000-0000000000b1','00000000-0000-7000-8000-0000000000c1','00000000-0000-7000-8000-00000000a11c'),
  ('00000000-0000-7000-8000-0000000000e1','00000000-0000-7000-8000-000000000d02','00000000-0000-7000-8000-0000000000b1','00000000-0000-7000-8000-0000000000c2','00000000-0000-7000-8000-00000000a11c'),
  ('00000000-0000-7000-8000-0000000000e2','00000000-0000-7000-8000-000000000d03','00000000-0000-7000-8000-0000000000b2',null,'00000000-0000-7000-8000-000000000b0b');
insert into app.notes (workspace_id,bill_id,author_id,body) values
  ('00000000-0000-7000-8000-0000000000e1','00000000-0000-7000-8000-0000000000b1','00000000-0000-7000-8000-00000000a11c','firm note');

-- 5. Workspace isolation, as the web role --------------------------------------
set local role kestrel_web;
select set_config('app.user_id','00000000-0000-7000-8000-000000000b0b',true);
do $$ begin
  if (select count(*) from app.watchlist_items) <> 1 then raise exception 'FAIL 5a: Bob sees % items', (select count(*) from app.watchlist_items); end if;
  if (select count(*) from app.notes) <> 0 then raise exception 'FAIL 5b: Bob sees firm notes'; end if;
  if (select count(*) from app.workspaces) <> 1 then raise exception 'FAIL 5c: Bob sees other workspaces'; end if;
end $$;

-- 6. Client guest boundary ------------------------------------------------------
select set_config('app.user_id','00000000-0000-7000-8000-00000000917a',true);
do $$ begin
  if (select count(*) from app.watchlist_items) <> 1 then raise exception 'FAIL 6a: guest sees % items', (select count(*) from app.watchlist_items); end if;
  if exists (select 1 from app.watchlist_items where client_id = '00000000-0000-7000-8000-0000000000c2') then raise exception 'FAIL 6b: guest sees client two'; end if;
  if (select count(*) from app.notes) <> 0 then raise exception 'FAIL 6c: guest sees notes'; end if;
  if (select count(*) from app.clients) <> 1 then raise exception 'FAIL 6d: guest sees other clients'; end if;
end $$;
do $$ begin
  begin
    insert into app.notes (workspace_id,bill_id,author_id,body) values ('00000000-0000-7000-8000-0000000000e1','00000000-0000-7000-8000-0000000000b1','00000000-0000-7000-8000-00000000917a','x');
    raise exception 'FAIL 6e: guest wrote a note';
  exception when insufficient_privilege then null; end;
end $$;

-- 7. No user set: nothing visible ---------------------------------------------
select set_config('app.user_id','',true);
do $$ begin
  if (select count(*) from app.watchlist_items) <> 0 then raise exception 'FAIL 7: rows visible with no user'; end if;
end $$;

-- 8. Web role cannot change a plan, edit the audit log, or write core ---------
select set_config('app.user_id','00000000-0000-7000-8000-00000000a11c',true);
do $$ begin
  begin update app.workspaces set plan = 'public'; raise exception 'FAIL 8a: web changed plan';
  exception when insufficient_privilege then null; end;
  insert into app.audit_log (workspace_id,actor_id,action,target_type,target_id) values ('00000000-0000-7000-8000-0000000000e1','00000000-0000-7000-8000-00000000a11c','test','x','1');
  begin delete from app.audit_log; raise exception 'FAIL 8b: web deleted audit rows';
  exception when insufficient_privilege then null; end;
  begin update core.bills set title = 'x'; raise exception 'FAIL 8c: web wrote core';
  exception when insufficient_privilege then null; end;
end $$;
-- 8e. The web role cannot read suppressed addresses
do $$ begin
  begin perform count(*) from app.email_suppressions; raise exception 'FAIL 8e: web read email_suppressions';
  exception when insufficient_privilege then null; end;
end $$;
-- 8d. Audit rows must name the signed-in user
do $$ begin
  begin
    insert into app.audit_log (workspace_id,actor_id,action,target_type,target_id) values ('00000000-0000-7000-8000-0000000000e1','00000000-0000-7000-8000-000000000b0b','spoof','x','1');
    raise exception 'FAIL 8d: audit row with another actor accepted';
  exception when insufficient_privilege then null; end;
end $$;
reset role;

-- 11. The web role can mark a delivery read, and change nothing else on it ----
select core.record_event('00000000-0000-7000-8000-0000000000b1','stage.changed','a>b',current_date,'{}',1);
insert into app.alert_rules (id,workspace_id,user_id,scope,event_types,channel,cadence) values
  ('00000000-0000-7000-8000-0000000000f1','00000000-0000-7000-8000-0000000000e1','00000000-0000-7000-8000-00000000a11c','{}','{stage.changed}','in_app','instant');
insert into app.deliveries (workspace_id,rule_id,user_id,event_id,channel)
  select '00000000-0000-7000-8000-0000000000e1','00000000-0000-7000-8000-0000000000f1','00000000-0000-7000-8000-00000000a11c', id, 'in_app'
  from core.event_keys where dedupe_key = 'a>b';
set local role kestrel_web;
select set_config('app.user_id','00000000-0000-7000-8000-00000000a11c',true);
update app.deliveries set read_at = now();
do $$ begin
  begin update app.deliveries set status = 'sent'; raise exception 'FAIL 11: web changed delivery status';
  exception when insufficient_privilege then null; end;
end $$;

-- 11b. Each user reads only their own matched rules, and the web role cannot write them (K-716)
reset role;
insert into app.delivery_rules (delivery_id, rule_id, workspace_id, user_id)
  select d.id, d.rule_id, d.workspace_id, d.user_id from app.deliveries d
   where d.rule_id = '00000000-0000-7000-8000-0000000000f1' on conflict do nothing;
set local role kestrel_web;
select set_config('app.user_id','00000000-0000-7000-8000-00000000a11c',true);
do $$ begin
  if (select count(*) from app.delivery_rules) <> 1 then raise exception 'FAIL 11b: owner sees % matched rules', (select count(*) from app.delivery_rules); end if;
  begin
    insert into app.delivery_rules (delivery_id, rule_id, workspace_id, user_id)
      select d.id, d.rule_id, d.workspace_id, d.user_id from app.deliveries d limit 1;
    raise exception 'FAIL 11b: web wrote a matched rule';
  exception when insufficient_privilege then null; end;
end $$;
select set_config('app.user_id','00000000-0000-7000-8000-00000000917a',true);
do $$ begin
  if (select count(*) from app.delivery_rules) <> 0 then raise exception 'FAIL 11b: another member sees matched rules'; end if;
end $$;

-- 11c. A delivery is its user's only while they belong to the workspace it came from (K-975)
select set_config('app.user_id','00000000-0000-7000-8000-00000000a11c',true);
do $$ begin
  if (select count(*) from app.deliveries) <> 1 then raise exception 'FAIL 11c: a member sees % deliveries', (select count(*) from app.deliveries); end if;
end $$;
reset role;
savepoint left_workspace;
delete from app.memberships where user_id = '00000000-0000-7000-8000-00000000a11c';
set local role kestrel_web;
do $$ declare n int; begin
  if (select count(*) from app.deliveries) <> 0 then raise exception 'FAIL 11c: a removed member reads a delivery'; end if;
  update app.deliveries set read_at = now(); get diagnostics n = row_count;
  if n <> 0 then raise exception 'FAIL 11c: a removed member marked a delivery'; end if;
end $$;
rollback to savepoint left_workspace;

-- 12. The pipeline panel obeys the client guest boundary ------------------------
reset role;
insert into app.ws_pipeline (workspace_id, client_id, stage, position, bill_count, moved_this_week, refreshed_at,
                             bill_ids, moved_bill_ids) values
  ('00000000-0000-7000-8000-0000000000e1','00000000-0000-7000-8000-0000000000c1','introduced','support',1,0,now(),'{}','{}'),
  ('00000000-0000-7000-8000-0000000000e1','00000000-0000-7000-8000-0000000000c2','introduced','support',1,0,now(),'{}','{}');
set local role kestrel_web;
select set_config('app.user_id','00000000-0000-7000-8000-00000000917a',true);
do $$ begin
  if (select count(*) from app.ws_pipeline) <> 1 then raise exception 'FAIL 12: guest sees % pipeline rows', (select count(*) from app.ws_pipeline); end if;
end $$;
reset role;
rollback;

-- 13. uuid_v7 sets version 7 and sorts by time ---------------------------------
do $$ declare a uuid := uuid_v7(); b uuid; begin
  perform pg_sleep(0.002); b := uuid_v7();
  if substr(a::text, 15, 1) <> '7' then raise exception 'FAIL 13a: version is %', substr(a::text, 15, 1); end if;
  if not (a < b) then raise exception 'FAIL 13b: not time-ordered'; end if;
end $$;
-- 13c. uuid_v7 needs no extension on the search path (Supabase keeps pgcrypto in extensions;
-- decision 0030). With only pg_catalog on the path, a pgcrypto call inside it would fail.
set search_path = pg_catalog;
discard plans;  -- earlier calls cached the function's plan
do $$ begin
  if substr(public.uuid_v7()::text, 15, 1) <> '7' then raise exception 'FAIL 13c: version'; end if;
end $$;
reset search_path;

-- 9. set_config(..., true) ends with the transaction (pooled connection) -------
begin;
select set_config('app.user_id','00000000-0000-7000-8000-00000000a11c',true);
commit;
do $$ begin
  if app.current_user_id() is not null then raise exception 'FAIL 9: user id outlived its transaction'; end if;
end $$;

-- 10. Invitation: works once, then stops -----------------------------------------
begin;
insert into app.users (id,auth_user_id,email) values
  ('00000000-0000-7000-8000-00000000a11c','u_a','alice@firm.test'),
  ('00000000-0000-7000-8000-0000000000dd','u_d','dana@firm.test');
insert into app.workspaces (id,slug,name,created_by) values ('00000000-0000-7000-8000-0000000000e1','w1','Firm','00000000-0000-7000-8000-00000000a11c');
insert into app.invitations (workspace_id,email,role,token_hash,invited_by) values
  ('00000000-0000-7000-8000-0000000000e1','dana@firm.test','editor',digest('tok','sha256'),'00000000-0000-7000-8000-00000000a11c');
set local role kestrel_web;
select set_config('app.user_id','00000000-0000-7000-8000-0000000000dd',true);
do $$ begin
  if app.accept_invitation('tok'::bytea) <> '00000000-0000-7000-8000-0000000000e1' then raise exception 'FAIL 10a'; end if;
  if app.role_in('00000000-0000-7000-8000-0000000000e1') <> 'editor' then raise exception 'FAIL 10b: role not granted'; end if;
  begin perform app.accept_invitation('tok'::bytea); raise exception 'FAIL 10c: token reused';
  exception when raise_exception then if sqlerrm like 'FAIL%' then raise; end if; end;
end $$;
-- 10d. A forwarded link does not work for a different email address
reset role;
insert into app.invitations (workspace_id,email,role,token_hash,invited_by) values
  ('00000000-0000-7000-8000-0000000000e1','someone@else.test','viewer',digest('tok2','sha256'),'00000000-0000-7000-8000-00000000a11c');
set local role kestrel_web;
select set_config('app.user_id','00000000-0000-7000-8000-0000000000dd',true);
do $$ begin
  begin perform app.accept_invitation('tok2'::bytea); raise exception 'FAIL 10d: invitation accepted by the wrong email';
  exception when raise_exception then if sqlerrm like 'FAIL%' then raise; end if; end;
end $$;
reset role;
rollback;

-- 14. Sign-in, workspace creation, and the invitation page, as the web role -------
begin;
set local role kestrel_web;
do $$ declare a uuid; b uuid; begin
  a := app.sign_in('u_new', 'new@firm.test', 'New');
  b := app.sign_in('u_new', 'renamed@firm.test', 'New Name');
  if a <> b then raise exception 'FAIL 14a: second sign-in made a new user'; end if;
  if app.sign_in('u_new', null, null) <> a then raise exception 'FAIL 14a2: lookup did not find the user'; end if;
  if app.sign_in('u_unknown', null, null) is not null then raise exception 'FAIL 14a3: lookup made a user'; end if;
  begin perform app.sign_in('', 'x@firm.test', null); raise exception 'FAIL 14b: empty account id accepted';
  exception when raise_exception then if sqlerrm like 'FAIL%' then raise; end if; end;
end $$;
-- 14a4. The read-only lookup (K-191) finds the user, not an unknown account, and not a deleted user
do $$ declare a uuid; begin
  a := app.sign_in('u_new', null, null);
  if app.user_for('u_new') is distinct from a then raise exception 'FAIL 14a4: user_for did not find the user'; end if;
  if app.user_for('u_unknown') is not null then raise exception 'FAIL 14a5: user_for found an unknown account'; end if;
  if (select provolatile from pg_proc where oid = 'app.user_for(text)'::regprocedure) <> 's' then
    raise exception 'FAIL 14a6: user_for is not stable'; end if;
end $$;
reset role;
insert into app.users (auth_user_id, email, deleted_at) values ('u_gone', 'gone@firm.test', now());
set local role kestrel_web;
do $$ begin
  if app.user_for('u_gone') is not null then raise exception 'FAIL 14a7: user_for found a deleted user'; end if;
end $$;
-- 14a8. The normalizer may ask whether a draft uses a version (K-184, decision 0280), not more.
-- It must see a draft through the forced policies of any other table, with no user set.
reset role;
insert into core.jurisdictions values ('ocd-jurisdiction/country:us/state:wa/government','state','Washington','wa','53','America/Los_Angeles','Washington State Legislature',null) on conflict do nothing;
insert into core.sessions (id,jurisdiction_id,identifier,name,kind,bill_numbering) values
  ('00000000-0000-7000-8000-000000000001','ocd-jurisdiction/country:us/state:wa/government','2025-2026','2025-26','biennium',true) on conflict do nothing;
insert into core.bills (id,jurisdiction_id,session_id,bill_type,base_number,identifier,title,stage,content_hash,changed_at) values
  ('00000000-0000-7000-8000-0000000000b1','ocd-jurisdiction/country:us/state:wa/government','00000000-0000-7000-8000-000000000001','HB',1000,'HB 1000','A','introduced','\x00',now()) on conflict do nothing;
insert into app.users (id,auth_user_id,email) values
  ('00000000-0000-7000-8000-00000000a11c','u_a','alice@firm.test') on conflict do nothing;
insert into app.workspaces (id,slug,name,created_by) values
  ('00000000-0000-7000-8000-0000000000e1','w1','Firm','00000000-0000-7000-8000-00000000a11c') on conflict do nothing;
insert into core.bill_versions (id, bill_id, source_version_key, version_label, ordinal, url) values
  ('00000000-0000-7000-8000-0000000000f1', '00000000-0000-7000-8000-0000000000b1', 'k184-a', 'Original', 1, 'https://example.test/a'),
  ('00000000-0000-7000-8000-0000000000f2', '00000000-0000-7000-8000-0000000000b1', 'k184-b', 'Substitute', 2, 'https://example.test/b');
insert into core.bill_version_sections (id, version_id, ordinal, heading, body, char_start, char_end) values
  ('00000000-0000-7000-8000-0000000000f3', '00000000-0000-7000-8000-0000000000f2', 1, 'Sec. 1.', 'x', 0, 1);
insert into app.amendment_drafts (id, workspace_id, bill_version_id, title, author_id) values
  ('00000000-0000-7000-8000-0000000000f4', '00000000-0000-7000-8000-0000000000e1', '00000000-0000-7000-8000-0000000000f1', 'K-184', '00000000-0000-7000-8000-00000000a11c');
insert into app.draft_revisions (workspace_id, draft_id, section_id, body, author_id) values
  ('00000000-0000-7000-8000-0000000000e1', '00000000-0000-7000-8000-0000000000f4', '00000000-0000-7000-8000-0000000000f3', 'edited', '00000000-0000-7000-8000-00000000a11c');
set local role kestrel_normalizer;
do $$ begin
  if app.version_has_drafts('00000000-0000-7000-8000-0000000000ff', array[]::uuid[]) then
    raise exception 'FAIL 14a8: version_has_drafts found a draft for a version with none'; end if;
  if not app.version_has_drafts('00000000-0000-7000-8000-0000000000f1', array[]::uuid[]) then
    raise exception 'FAIL 14a8b: version_has_drafts missed a draft based on the version'; end if;
  if not app.version_has_drafts('00000000-0000-7000-8000-0000000000f2', array['00000000-0000-7000-8000-0000000000f3']::uuid[]) then
    raise exception 'FAIL 14a8c: version_has_drafts missed a revision of the version''s section'; end if;
  begin
    perform 1 from app.amendment_drafts;
    raise exception 'FAIL 14a9: the normalizer read app.amendment_drafts';
  exception when insufficient_privilege then null; end;
end $$;
reset role;
set local role kestrel_web;
select set_config('app.user_id', app.sign_in('u_new', 'renamed@firm.test', 'New Name')::text, true);
do $$ declare ws uuid; begin
  if (select email from app.users where id = app.current_user_id()) <> 'renamed@firm.test' then
    raise exception 'FAIL 14c: sign-in did not update the email'; end if;
  ws := app.create_workspace('new-firm', 'New firm');
  if app.role_in(ws) <> 'owner' then raise exception 'FAIL 14d: creator is not the owner'; end if;
  if (select count(*) from app.workspaces where id = ws) <> 1 then raise exception 'FAIL 14e: creator cannot read it'; end if;
  insert into app.invitations (workspace_id, email, role, note, token_hash, invited_by)
  values (ws, 'guest@else.test', 'viewer', 'Welcome', digest('tok3', 'sha256'), app.current_user_id());
  perform set_config('test.ws', ws::text, true);
end $$;
-- 14f. A user cannot make themselves a member of a workspace they did not create
reset role;
insert into app.users (id, auth_user_id, email) values ('00000000-0000-7000-8000-0000000000ee', 'u_e', 'eve@else.test');
set local role kestrel_web;
select set_config('app.user_id', '00000000-0000-7000-8000-0000000000ee', true);
do $$ begin
  begin
    insert into app.memberships (user_id, workspace_id, role)
    values ('00000000-0000-7000-8000-0000000000ee', current_setting('test.ws')::uuid, 'owner');
    raise exception 'FAIL 14f: self-granted membership accepted';
  exception when insufficient_privilege then null; end;
end $$;
-- 14g. The invitation page reads the workspace with only the token, and puts the caller back
select set_config('app.user_id', '', true);
do $$ declare p record; begin
  select * into p from app.invitation_preview('tok3'::bytea);
  if p.workspace_name is distinct from 'New firm' or p.role <> 'viewer' or p.note <> 'Welcome'
     or p.inviter_name <> 'New Name' or p.bill_count <> 0 then
    raise exception 'FAIL 14g: preview returned %', p; end if;
  if app.current_user_id() is not null then raise exception 'FAIL 14h: preview left the inviter set'; end if;
  if exists (select 1 from app.invitation_preview('wrong'::bytea)) then raise exception 'FAIL 14i: wrong token previewed'; end if;
  if (select count(*) from app.workspaces) <> 0 then raise exception 'FAIL 14j: anonymous caller reads workspaces'; end if;
end $$;
-- 14k. The invitee's menu lists the invitation, and accepting by id makes them a member
reset role;
insert into app.users (id, auth_user_id, email) values ('00000000-0000-7000-8000-0000000000ef', 'u_g', 'guest@else.test');
set local role kestrel_web;
select set_config('app.user_id', '00000000-0000-7000-8000-0000000000ee', true);
do $$ begin
  if exists (select 1 from app.my_invitations()) then raise exception 'FAIL 14k: another address sees the invitation'; end if;
  begin
    perform app.accept_invitation_by_id((select id from app.invitations limit 1));
    raise exception 'FAIL 14l: invitation for another address accepted';
  exception when raise_exception then if sqlerrm like 'FAIL%' then raise; end if; end;
end $$;
select set_config('app.user_id', '00000000-0000-7000-8000-0000000000ef', true);
do $$ declare p record; ws uuid; begin
  select * into p from app.my_invitations();
  if p.workspace_name is distinct from 'New firm' or p.role <> 'viewer' or p.inviter_name <> 'New Name' then
    raise exception 'FAIL 14m: menu returned %', p; end if;
  if app.current_user_id() <> '00000000-0000-7000-8000-0000000000ef' then raise exception 'FAIL 14n: caller not put back'; end if;
  ws := app.accept_invitation_by_id(p.id);
  if app.role_in(ws) <> 'viewer' then raise exception 'FAIL 14o: accepting did not add the membership'; end if;
  if exists (select 1 from app.my_invitations()) then raise exception 'FAIL 14p: accepted invitation still listed'; end if;
end $$;
reset role;
rollback;

-- 15. No app function calls pgcrypto by name. Supabase keeps pgcrypto in the extensions schema,
-- which is not on these functions' search path (decision 0030); built-ins like sha256() work.
do $$ declare f text; begin
  select string_agg(p.oid::regprocedure::text, ', ') into f
  from pg_proc p
  where p.pronamespace = 'app'::regnamespace
    and p.prosrc ~ '\m(digest|hmac|crypt|gen_salt|gen_random_bytes|pgp_\w+|armor|dearmor)\s*\(';
  if f is not null then raise exception 'FAIL 15: app functions call pgcrypto: %', f; end if;
end $$;

-- 16. core.vote_cast_flags reads each cast's party majority for its own vote (decision 0062) and
-- agrees with core.vote_party_majorities: a majority, a tie, an independent, and no party.
begin;
insert into core.jurisdictions values ('ocd-jurisdiction/country:us/state:wa/government','state','Washington','wa','53','America/Los_Angeles','Washington State Legislature',null);
insert into core.chambers values ('wa-lower','ocd-jurisdiction/country:us/state:wa/government','lower','House of Representatives','Representative',98,2);
insert into core.sessions (id,jurisdiction_id,identifier,name,kind,bill_numbering) values
  ('00000000-0000-7000-8000-000000000001','ocd-jurisdiction/country:us/state:wa/government','2025-2026','2025-26','biennium',true);
insert into core.votes (id,session_id,chamber_id,voted_on,motion,motion_kind,threshold,record_kind,source_key) values
  ('00000000-0000-7000-8000-0000000016a1','00000000-0000-7000-8000-000000000001','wa-lower','2026-02-01','Final passage','passage','majority_elected','roll_call','t16-1'),
  ('00000000-0000-7000-8000-0000000016a2','00000000-0000-7000-8000-000000000001','wa-lower','2026-02-02','Final passage','passage','majority_elected','roll_call','t16-2');
insert into core.vote_casts (vote_id,name_raw,position,party_at_vote) values
  ('00000000-0000-7000-8000-0000000016a1','D1','aye','Democratic'),
  ('00000000-0000-7000-8000-0000000016a1','D2','aye','Democratic'),
  ('00000000-0000-7000-8000-0000000016a1','D3','nay','Democratic'),
  ('00000000-0000-7000-8000-0000000016a1','R1','nay','Republican'),
  ('00000000-0000-7000-8000-0000000016a1','R2','aye','Republican'),
  ('00000000-0000-7000-8000-0000000016a1','I1','nay','Independent'),
  ('00000000-0000-7000-8000-0000000016a1','X1','aye',null),
  ('00000000-0000-7000-8000-0000000016a2','D1','nay','Democratic'),
  ('00000000-0000-7000-8000-0000000016a2','R1','nay','Republican');
do $$ declare n int; b int; begin
  select count(*) into n
    from core.vote_cast_flags f
    left join core.vote_party_majorities pm on pm.vote_id = f.vote_id and pm.party = f.party_at_vote
   where f.party_majority is distinct from pm.majority;
  if n <> 0 then raise exception 'FAIL 16a: % casts disagree with vote_party_majorities', n; end if;
  select count(*) filter (where broke_with_party) into b from core.vote_cast_flags;
  if b <> 1 then raise exception 'FAIL 16b: % party breaks, expected 1 (D3)', b; end if;
  if exists (select 1 from core.vote_cast_flags where party_at_vote in ('Republican', 'Independent') and party_majority is not null and vote_id = '00000000-0000-7000-8000-0000000016a1')
    then raise exception 'FAIL 16c: a tie or an independent has a majority'; end if;
end $$;
rollback;

-- 17. Detailed summaries and related bills (K-54, decision 0065): the normalizer writes them, the
-- web role only reads them, and the checks hold.
begin;
insert into core.jurisdictions values ('ocd-jurisdiction/country:us/state:wa/government','state','Washington','wa','53','America/Los_Angeles','Washington State Legislature',null);
insert into core.sessions (id,jurisdiction_id,identifier,name,kind,bill_numbering) values
  ('00000000-0000-7000-8000-000000000001','ocd-jurisdiction/country:us/state:wa/government','2025-2026','2025-26','biennium',true);
insert into core.bills (id,jurisdiction_id,session_id,bill_type,base_number,identifier,title,stage,content_hash,changed_at) values
  ('00000000-0000-7000-8000-0000000017b1','ocd-jurisdiction/country:us/state:wa/government','00000000-0000-7000-8000-000000000001','HB',1,'HB 1','One','introduced','\x00',now()),
  ('00000000-0000-7000-8000-0000000017b2','ocd-jurisdiction/country:us/state:wa/government','00000000-0000-7000-8000-000000000001','HB',2,'HB 2','Two','introduced','\x00',now());
insert into core.bill_versions (id,bill_id,source_version_key,version_label,ordinal,url) values
  ('00000000-0000-7000-8000-0000000017c1','00000000-0000-7000-8000-0000000017b1','v1','Original',1,'https://example.test/1'),
  ('00000000-0000-7000-8000-0000000017c2','00000000-0000-7000-8000-0000000017b2','v1','Original',1,'https://example.test/2');
do $$ begin
  if not has_table_privilege('kestrel_normalizer', 'core.detailed_summaries', 'insert')
     or not has_table_privilege('kestrel_normalizer', 'core.related_bills', 'delete')
     or not has_table_privilege('kestrel_normalizer', 'core.bill_minhash', 'update')
    then raise exception 'FAIL 17a: the normalizer cannot write the K-54 tables'; end if;
  if has_table_privilege('kestrel_web', 'core.detailed_summaries', 'insert')
     or has_table_privilege('kestrel_web', 'core.related_bills', 'insert')
     or has_table_privilege('kestrel_web', 'core.bill_minhash', 'update')
     or not has_table_privilege('kestrel_web', 'core.related_bills', 'select')
     or not has_table_privilege('kestrel_web', 'core.detailed_summaries', 'select')
    then raise exception 'FAIL 17b: the web role must only read the K-54 tables'; end if;
  begin
    insert into core.detailed_summaries (version_id,prompt_version,model,body,input_chars,text_chars)
      values ('00000000-0000-7000-8000-0000000017c1','p','m','[]',1,1);
    raise exception 'FAIL 17c: a detailed summary body that is not an object';
  exception when check_violation then null; end;
  begin
    insert into core.detailed_summaries (version_id,prompt_version,model,body,input_chars,text_chars)
      values ('00000000-0000-7000-8000-0000000017c1','p','m','{}',10,5);
    raise exception 'FAIL 17d: more input than text';
  exception when check_violation then null; end;
  begin
    insert into core.related_bills (bill_id,related_bill_id,same_jurisdiction,rank,similarity,version_id,related_version_id,method)
      values ('00000000-0000-7000-8000-0000000017b1','00000000-0000-7000-8000-0000000017b1',true,1,0.5,
              '00000000-0000-7000-8000-0000000017c1','00000000-0000-7000-8000-0000000017c1','m');
    raise exception 'FAIL 17e: a bill related to itself';
  exception when check_violation then null; end;
  begin
    insert into core.related_bills (bill_id,related_bill_id,same_jurisdiction,rank,similarity,version_id,related_version_id,method)
      values ('00000000-0000-7000-8000-0000000017b1','00000000-0000-7000-8000-0000000017b2',true,11,0.5,
              '00000000-0000-7000-8000-0000000017c1','00000000-0000-7000-8000-0000000017c2','m');
    raise exception 'FAIL 17f: rank past 10';
  exception when check_violation then null; end;
  insert into core.related_bills (bill_id,related_bill_id,same_jurisdiction,rank,similarity,version_id,related_version_id,method)
    values ('00000000-0000-7000-8000-0000000017b1','00000000-0000-7000-8000-0000000017b2',true,1,0.5,
            '00000000-0000-7000-8000-0000000017c1','00000000-0000-7000-8000-0000000017c2','m');
  delete from core.bills where id = '00000000-0000-7000-8000-0000000017b2';
  if exists (select 1 from core.related_bills) then raise exception 'FAIL 17g: a deleted bill stays related'; end if;
end $$;
rollback;

-- 18. Summary lengths (K-61, decision 0072): the normalizer writes them, the web role only reads
-- them, a one-sentence summary stays under 280 characters, and a row holds at least one length.
begin;
insert into core.jurisdictions values ('ocd-jurisdiction/country:us/state:wa/government','state','Washington','wa','53','America/Los_Angeles','Washington State Legislature',null);
insert into core.sessions (id,jurisdiction_id,identifier,name,kind,bill_numbering) values
  ('00000000-0000-7000-8000-000000000001','ocd-jurisdiction/country:us/state:wa/government','2025-2026','2025-26','biennium',true);
insert into core.bills (id,jurisdiction_id,session_id,bill_type,base_number,identifier,title,stage,content_hash,changed_at) values
  ('00000000-0000-7000-8000-0000000018b1','ocd-jurisdiction/country:us/state:wa/government','00000000-0000-7000-8000-000000000001','HB',1,'HB 1','One','introduced','\x00',now());
insert into core.bill_versions (id,bill_id,source_version_key,version_label,ordinal,url) values
  ('00000000-0000-7000-8000-0000000018c1','00000000-0000-7000-8000-0000000018b1','v1','Original',1,'https://example.test/1');
do $$ begin
  if not has_table_privilege('kestrel_normalizer', 'core.summary_lengths', 'insert')
    then raise exception 'FAIL 18a: the normalizer cannot write core.summary_lengths'; end if;
  if has_table_privilege('kestrel_web', 'core.summary_lengths', 'insert')
     or has_table_privilege('kestrel_web', 'core.summary_lengths', 'update')
     or not has_table_privilege('kestrel_web', 'core.summary_lengths', 'select')
    then raise exception 'FAIL 18b: the web role must only read core.summary_lengths'; end if;
  begin
    insert into core.summary_lengths (version_id,prompt_version,model,one_sentence,input_chars,text_chars)
      values ('00000000-0000-7000-8000-0000000018c1','p','m',repeat('a',281),1,1);
    raise exception 'FAIL 18c: a one-sentence summary of 281 characters';
  exception when check_violation then null; end;
  begin
    insert into core.summary_lengths (version_id,prompt_version,model,input_chars,text_chars)
      values ('00000000-0000-7000-8000-0000000018c1','p','m',1,1);
    raise exception 'FAIL 18d: a row with no length';
  exception when check_violation then null; end;
  begin
    insert into core.summary_lengths (version_id,prompt_version,model,legal,input_chars,text_chars)
      values ('00000000-0000-7000-8000-0000000018c1','p','m','[]',1,1);
    raise exception 'FAIL 18e: a legal detail that is not an object';
  exception when check_violation then null; end;
  insert into core.summary_lengths (version_id,prompt_version,model,one_sentence,input_chars,text_chars)
    values ('00000000-0000-7000-8000-0000000018c1','p','m',repeat('a',280),1,1);
  delete from core.bill_versions where id = '00000000-0000-7000-8000-0000000018c1';
  if exists (select 1 from core.summary_lengths) then raise exception 'FAIL 18f: a deleted version keeps its lengths'; end if;
end $$;
rollback;

-- 19. K-58: comparisons are written by the normalizer only and hold 2 to 6 bills.
begin;
do $$ begin
  if not has_table_privilege('kestrel_normalizer', 'core.bill_comparisons', 'insert')
    then raise exception 'FAIL 19a: the normalizer cannot write core.bill_comparisons'; end if;
  if has_table_privilege('kestrel_web', 'core.bill_comparisons', 'insert')
     or not has_table_privilege('kestrel_web', 'core.bill_comparisons', 'select')
    then raise exception 'FAIL 19b: the web role must only read core.bill_comparisons'; end if;
  begin
    insert into core.bill_comparisons (set_key,bill_ids,inputs,inputs_key,prompt_version,model,body)
      values ('a','{00000000-0000-7000-8000-0000000018a1}','[]','k','p','m','{}');
    raise exception 'FAIL 19c: a comparison of one bill';
  exception when check_violation then null; end;
  begin
    insert into core.bill_comparisons (set_key,bill_ids,inputs,inputs_key,prompt_version,model,body)
      values ('a','{00000000-0000-7000-8000-0000000018a1,00000000-0000-7000-8000-0000000018a2}','[]','k','p','m','[]');
    raise exception 'FAIL 19d: a comparison body that is not an object';
  exception when check_violation then null; end;
  insert into core.bill_comparisons (set_key,bill_ids,inputs,inputs_key,prompt_version,model,body)
    values ('a','{00000000-0000-7000-8000-0000000018a1,00000000-0000-7000-8000-0000000018a2}','[]','k','p','m','{}');
  begin
    insert into core.bill_comparisons (set_key,bill_ids,inputs,inputs_key,prompt_version,model,body)
      values ('a','{00000000-0000-7000-8000-0000000018a1,00000000-0000-7000-8000-0000000018a2}','[]','k','p','m','{}');
    raise exception 'FAIL 19e: the same comparison twice';
  exception when unique_violation then null; end;
end $$;
rollback;

-- 20. K-88: graded positions (decisions 0141 and 0143). One position per bill and client in a
-- workspace, however many lists track the bill, the
-- fixed scale, conditions only on the two conditional grades, and row-level security: members
-- read, editors write, viewers do not, a client guest sees only their own client's positions,
-- and another workspace sees none.
begin;
insert into core.jurisdictions values ('ocd-jurisdiction/country:us/state:wa/government','state','Washington','wa','53','America/Los_Angeles','Washington State Legislature',null);
insert into core.sessions (id,jurisdiction_id,identifier,name,kind,bill_numbering) values
  ('00000000-0000-7000-8000-000000000001','ocd-jurisdiction/country:us/state:wa/government','2025-2026','2025-26','biennium',true);
insert into core.bills (id,jurisdiction_id,session_id,bill_type,base_number,identifier,title,stage,content_hash,changed_at) values
  ('00000000-0000-7000-8000-0000000000b1','ocd-jurisdiction/country:us/state:wa/government','00000000-0000-7000-8000-000000000001','HB',1000,'HB 1000','A','introduced','\x00',now());
insert into app.users (id,auth_user_id,email) values
  ('00000000-0000-7000-8000-00000000a11c','u_a','alice@firm.test'),
  ('00000000-0000-7000-8000-000000000b0b','u_b','bob@other.test'),
  ('00000000-0000-7000-8000-00000000917a','u_g','gina@client.test'),
  ('00000000-0000-7000-8000-000000000f1c','u_v','vic@firm.test');
insert into app.workspaces (id,slug,name,plan,created_by) values
  ('00000000-0000-7000-8000-0000000000e1','w1','Firm','firm','00000000-0000-7000-8000-00000000a11c'),
  ('00000000-0000-7000-8000-0000000000e2','w2','Other','team','00000000-0000-7000-8000-000000000b0b');
insert into app.clients (id,workspace_id,name) values
  ('00000000-0000-7000-8000-0000000000c1','00000000-0000-7000-8000-0000000000e1','Client One'),
  ('00000000-0000-7000-8000-0000000000c2','00000000-0000-7000-8000-0000000000e1','Client Two');
insert into app.memberships (user_id,workspace_id,role,client_id) values
  ('00000000-0000-7000-8000-00000000a11c','00000000-0000-7000-8000-0000000000e1','editor',null),
  ('00000000-0000-7000-8000-000000000b0b','00000000-0000-7000-8000-0000000000e2','owner',null),
  ('00000000-0000-7000-8000-00000000917a','00000000-0000-7000-8000-0000000000e1','guest','00000000-0000-7000-8000-0000000000c1'),
  ('00000000-0000-7000-8000-000000000f1c','00000000-0000-7000-8000-0000000000e1','viewer',null);
insert into app.watchlists (id,workspace_id,name,created_by) values
  ('00000000-0000-7000-8000-000000000d01','00000000-0000-7000-8000-0000000000e1','Firm list','00000000-0000-7000-8000-00000000a11c'),
  ('00000000-0000-7000-8000-000000000d03','00000000-0000-7000-8000-0000000000e2','Bob list','00000000-0000-7000-8000-000000000b0b');
insert into app.watchlist_items (id,workspace_id,watchlist_id,bill_id,client_id,added_by) values
  ('00000000-0000-7000-8000-0000000020a1','00000000-0000-7000-8000-0000000000e1','00000000-0000-7000-8000-000000000d01','00000000-0000-7000-8000-0000000000b1',null,'00000000-0000-7000-8000-00000000a11c'),
  ('00000000-0000-7000-8000-0000000020a2','00000000-0000-7000-8000-0000000000e2','00000000-0000-7000-8000-000000000d03','00000000-0000-7000-8000-0000000000b1',null,'00000000-0000-7000-8000-000000000b0b');
insert into app.positions (workspace_id,bill_id,client_id,grade,tags,set_by) values
  ('00000000-0000-7000-8000-0000000000e2','00000000-0000-7000-8000-0000000000b1',null,'oppose','{}','00000000-0000-7000-8000-000000000b0b');

-- 20a. As an editor of W1: one position per client and one for the workspace.
set local role kestrel_web;
select set_config('app.user_id','00000000-0000-7000-8000-00000000a11c',true);
insert into app.positions (workspace_id,bill_id,client_id,grade,reason,tags,set_by) values
  ('00000000-0000-7000-8000-0000000000e1','00000000-0000-7000-8000-0000000000b1','00000000-0000-7000-8000-0000000000c1','support','Helps nurses','{Priority}','00000000-0000-7000-8000-00000000a11c'),
  ('00000000-0000-7000-8000-0000000000e1','00000000-0000-7000-8000-0000000000b1','00000000-0000-7000-8000-0000000000c2','oppose_unless_amended','Costs','{}','00000000-0000-7000-8000-00000000a11c'),
  ('00000000-0000-7000-8000-0000000000e1','00000000-0000-7000-8000-0000000000b1',null,'neutral',null,'{}','00000000-0000-7000-8000-00000000a11c');
do $$ begin
  if (select count(*) from app.positions) <> 3 then raise exception 'FAIL 20a: editor sees % positions', (select count(*) from app.positions); end if;
  begin
    insert into app.positions (workspace_id,bill_id,client_id,grade,tags,set_by) values
      ('00000000-0000-7000-8000-0000000000e1','00000000-0000-7000-8000-0000000000b1',null,'oppose','{}','00000000-0000-7000-8000-00000000a11c');
    raise exception 'FAIL 20b: two workspace positions on one bill';
  exception when unique_violation then null; end;
  begin
    insert into app.positions (workspace_id,bill_id,client_id,grade,tags,set_by) values
      ('00000000-0000-7000-8000-0000000000e1','00000000-0000-7000-8000-0000000000b1','00000000-0000-7000-8000-0000000000c1','amend','{}','00000000-0000-7000-8000-00000000a11c');
    raise exception 'FAIL 20c: a grade off the scale';
  exception when check_violation then null; end;
  begin
    update app.positions set condition = 'strike section 2' where grade = 'neutral';
    raise exception 'FAIL 20d: a condition on a grade that is not conditional';
  exception when check_violation then null; end;
  update app.positions set condition = 'strike section 2' where grade = 'oppose_unless_amended';
  -- 20e. Another workspace's position cannot be written into this one's view, or seen.
  if exists (select 1 from app.positions where workspace_id = '00000000-0000-7000-8000-0000000000e2')
    then raise exception 'FAIL 20e: editor sees another workspace''s position'; end if;
end $$;

-- 20f. A viewer reads every position and changes none.
select set_config('app.user_id','00000000-0000-7000-8000-000000000f1c',true);
do $$ declare n int; begin
  if (select count(*) from app.positions) <> 3 then raise exception 'FAIL 20f: viewer sees % positions', (select count(*) from app.positions); end if;
  update app.positions set grade = 'strong_oppose';
  get diagnostics n = row_count;
  if n <> 0 then raise exception 'FAIL 20g: viewer changed % positions', n; end if;
  begin
    insert into app.positions (workspace_id,bill_id,client_id,grade,tags,set_by) values
      ('00000000-0000-7000-8000-0000000000e1','00000000-0000-7000-8000-0000000000b1','00000000-0000-7000-8000-0000000000c1','oppose','{}','00000000-0000-7000-8000-000000000f1c');
    raise exception 'FAIL 20h: viewer wrote a position';
  exception when insufficient_privilege then null; end;
end $$;

-- 20i. A client guest sees only their own client's position: not the other client's, and not
-- the workspace's own.
select set_config('app.user_id','00000000-0000-7000-8000-00000000917a',true);
do $$ begin
  if (select count(*) from app.positions) <> 1 then raise exception 'FAIL 20i: guest sees % positions', (select count(*) from app.positions); end if;
  if exists (select 1 from app.positions where client_id is distinct from '00000000-0000-7000-8000-0000000000c1')
    then raise exception 'FAIL 20j: guest sees a position not held for their client'; end if;
end $$;

-- 20k. Another workspace sees only its own.
select set_config('app.user_id','00000000-0000-7000-8000-000000000b0b',true);
do $$ begin
  if (select count(*) from app.positions) <> 1 then raise exception 'FAIL 20k: Bob sees % positions', (select count(*) from app.positions); end if;
end $$;

-- 20l. No user set: nothing visible. A position belongs to the bill, not to one list's item, so
-- removing an item does not cascade to it: the web app removes a bill's positions when the last
-- list in the workspace drops the bill (decision 0143).
select set_config('app.user_id','',true);
do $$ begin
  if (select count(*) from app.positions) <> 0 then raise exception 'FAIL 20l: positions visible with no user'; end if;
end $$;
reset role;
delete from app.watchlist_items where id = '00000000-0000-7000-8000-0000000020a1';
do $$ begin
  if exists (select 1 from information_schema.columns
              where table_schema = 'app' and table_name = 'positions' and column_name = 'item_id')
    then raise exception 'FAIL 20m: positions are keyed by item, not by bill'; end if;
  if not has_table_privilege('kestrel_ingest', 'app.positions', 'select')
     or has_table_privilege('kestrel_ingest', 'app.positions', 'insert')
    then raise exception 'FAIL 20n: the ingest role must only read app.positions'; end if;
end $$;
rollback;

-- 21. Bot tables (K-78): identities and messages stay in their workspace, an email identity is
-- the member's own address, a replayed message id is refused, and the sender lookup answers
-- only verified identities of current members.
begin;
insert into app.users (id,auth_user_id,email) values
  ('00000000-0000-7000-8000-00000000a11c','u_a','Alice@Firm.test'),
  ('00000000-0000-7000-8000-000000000b0b','u_b','bob@other.test'),
  ('00000000-0000-7000-8000-00000000917a','u_g','gina@client.test');
insert into app.workspaces (id,slug,name,plan,created_by) values
  ('00000000-0000-7000-8000-0000000000e1','w1','Firm','firm','00000000-0000-7000-8000-00000000a11c'),
  ('00000000-0000-7000-8000-0000000000e2','w2','Other','team','00000000-0000-7000-8000-000000000b0b');
insert into app.clients (id,workspace_id,name) values ('00000000-0000-7000-8000-0000000000c1','00000000-0000-7000-8000-0000000000e1','Client One');
insert into app.memberships (user_id,workspace_id,role,client_id) values
  ('00000000-0000-7000-8000-00000000a11c','00000000-0000-7000-8000-0000000000e1','owner',null),
  ('00000000-0000-7000-8000-000000000b0b','00000000-0000-7000-8000-0000000000e2','owner',null),
  ('00000000-0000-7000-8000-000000000b0b','00000000-0000-7000-8000-0000000000e1','editor',null),
  ('00000000-0000-7000-8000-00000000917a','00000000-0000-7000-8000-0000000000e1','guest','00000000-0000-7000-8000-0000000000c1');
set local role kestrel_web;

-- 21a. Each member links only their own address, in a workspace they belong to.
select set_config('app.user_id','00000000-0000-7000-8000-00000000a11c',true);
insert into app.channel_identities (workspace_id,user_id,provider,external_id) values ('00000000-0000-7000-8000-0000000000e1','00000000-0000-7000-8000-00000000a11c','email','alice@firm.test');
update app.channel_identities set verified_at = now();
do $$ begin
  begin
    insert into app.channel_identities (workspace_id,user_id,provider,external_id) values ('00000000-0000-7000-8000-0000000000e1','00000000-0000-7000-8000-00000000a11c','email','bob@other.test');
    raise exception 'FAIL 21a: linked another member''s address';
  exception when insufficient_privilege then null; end;
  begin
    insert into app.channel_identities (workspace_id,user_id,provider,external_id) values ('00000000-0000-7000-8000-0000000000e2','00000000-0000-7000-8000-00000000a11c','slack','T1:UA');
    raise exception 'FAIL 21b: linked an identity in a workspace that is not hers';
  exception when insufficient_privilege then null; end;
  begin
    insert into app.channel_identities (workspace_id,user_id,provider,external_id) values ('00000000-0000-7000-8000-0000000000e1','00000000-0000-7000-8000-000000000b0b','slack','T1:UB');
    raise exception 'FAIL 21c: linked an identity for another user';
  exception when insufficient_privilege then null; end;
  begin
    update app.channel_identities set external_id = 'bob@other.test';
    raise exception 'FAIL 21d: repointed a verified identity';
  exception when insufficient_privilege then null; end;
end $$;
select set_config('app.user_id','00000000-0000-7000-8000-000000000b0b',true);
insert into app.channel_identities (workspace_id,user_id,provider,external_id,verified_at) values
  ('00000000-0000-7000-8000-0000000000e2','00000000-0000-7000-8000-000000000b0b','email','bob@other.test',now()),
  ('00000000-0000-7000-8000-0000000000e1','00000000-0000-7000-8000-000000000b0b','email','bob@other.test',now()),
  ('00000000-0000-7000-8000-0000000000e2','00000000-0000-7000-8000-000000000b0b','slack','T2:UB',null);
select set_config('app.user_id','00000000-0000-7000-8000-00000000917a',true);
insert into app.channel_identities (workspace_id,user_id,provider,external_id,verified_at) values ('00000000-0000-7000-8000-0000000000e1','00000000-0000-7000-8000-00000000917a','email','gina@client.test',now());

-- 21e. Who sees which identity: your own, and an owner or admin sees the workspace's.
do $$ begin
  if (select count(*) from app.channel_identities) <> 1 then raise exception 'FAIL 21e: guest sees % identities', (select count(*) from app.channel_identities); end if;
end $$;
select set_config('app.user_id','00000000-0000-7000-8000-000000000b0b',true);
do $$ begin
  if (select count(*) from app.channel_identities) <> 3 then raise exception 'FAIL 21f: Bob sees % identities', (select count(*) from app.channel_identities); end if;
  if exists (select 1 from app.channel_identities where user_id <> '00000000-0000-7000-8000-000000000b0b') then raise exception 'FAIL 21g: an editor sees other members'' identities'; end if;
end $$;
select set_config('app.user_id','00000000-0000-7000-8000-00000000a11c',true);
do $$ begin
  if (select count(*) from app.channel_identities) <> 3 then raise exception 'FAIL 21h: the W1 owner sees % identities', (select count(*) from app.channel_identities); end if;
  if exists (select 1 from app.channel_identities where workspace_id <> '00000000-0000-7000-8000-0000000000e1') then raise exception 'FAIL 21i: the W1 owner sees another workspace''s identity'; end if;
end $$;

-- 21j. Bot messages: written as the matched member, once per external message id.
insert into app.bot_messages (workspace_id,user_id,channel,external_message_id,raw_input,parser,status) values
  ('00000000-0000-7000-8000-0000000000e1','00000000-0000-7000-8000-00000000a11c','email','<m1@firm.test>','Track HB 1000','regex','success');
do $$ declare n int; begin
  begin
    insert into app.bot_messages (workspace_id,user_id,channel,external_message_id,parser,status) values ('00000000-0000-7000-8000-0000000000e1','00000000-0000-7000-8000-00000000a11c','email','<m1@firm.test>','regex','success');
    raise exception 'FAIL 21j: a replayed message id was written twice';
  exception when unique_violation then null; end;
  begin
    insert into app.bot_messages (workspace_id,user_id,channel,external_message_id,parser,status) values ('00000000-0000-7000-8000-0000000000e1','00000000-0000-7000-8000-000000000b0b','email','<m2@firm.test>','regex','success');
    raise exception 'FAIL 21k: wrote a bot message as another user';
  exception when insufficient_privilege then null; end;
  begin
    insert into app.bot_messages (workspace_id,user_id,channel,external_message_id,parser,status) values ('00000000-0000-7000-8000-0000000000e2','00000000-0000-7000-8000-00000000a11c','email','<m3@firm.test>','regex','success');
    raise exception 'FAIL 21l: wrote a bot message into a workspace that is not hers';
  exception when insufficient_privilege then null; end;
  update app.bot_messages set status = 'failed', error = 'x';
  get diagnostics n = row_count;
  if n <> 1 then raise exception 'FAIL 21m: could not record the outcome'; end if;
  begin
    update app.bot_messages set raw_input = 'changed';
    raise exception 'FAIL 21n: the web role changed raw_input';
  exception when insufficient_privilege then null; end;
  begin
    delete from app.bot_messages;
    raise exception 'FAIL 21o: the web role deleted a bot message';
  exception when insufficient_privilege then null; end;
end $$;
select set_config('app.user_id','00000000-0000-7000-8000-000000000b0b',true);
insert into app.bot_messages (workspace_id,user_id,channel,external_message_id,parser,status) values ('00000000-0000-7000-8000-0000000000e2','00000000-0000-7000-8000-000000000b0b','slack','Ev1','model','ambiguous');
do $$ begin
  if (select count(*) from app.bot_messages) <> 1 then raise exception 'FAIL 21p: Bob sees % bot messages', (select count(*) from app.bot_messages); end if;
end $$;
select set_config('app.user_id','00000000-0000-7000-8000-00000000917a',true);
do $$ begin
  if (select count(*) from app.bot_messages) <> 0 then raise exception 'FAIL 21q: a guest sees others'' bot messages'; end if;
end $$;
select set_config('app.user_id','',true);
do $$ begin
  if (select count(*) from app.bot_messages) + (select count(*) from app.channel_identities) <> 0
    then raise exception 'FAIL 21r: bot rows visible with no user'; end if;
end $$;

-- 21s. The sender lookup: verified identities of current members only, any case of the address,
-- and the caller's id is put back.
do $$ begin
  if (select count(*) from app.bot_senders('email', 'Bob@Other.test')) <> 2 then raise exception 'FAIL 21s: Bob''s address matches % workspaces', (select count(*) from app.bot_senders('email', 'Bob@Other.test')); end if;
  if (select role from app.bot_senders('email', 'gina@client.test')) <> 'guest' then raise exception 'FAIL 21t: the guest''s role is not returned'; end if;
  if exists (select 1 from app.bot_senders('slack', 'T2:UB')) then raise exception 'FAIL 21u: an unverified identity matched'; end if;
  if exists (select 1 from app.bot_senders('email', 'nobody@else.test')) then raise exception 'FAIL 21v: an unknown sender matched'; end if;
  if current_setting('app.user_id', true) <> '' then raise exception 'FAIL 21w: the lookup left app.user_id set'; end if;
end $$;
reset role;
delete from app.memberships where user_id = '00000000-0000-7000-8000-000000000b0b' and workspace_id = '00000000-0000-7000-8000-0000000000e1';
update app.workspaces set deleted_at = now() where id = '00000000-0000-7000-8000-0000000000e2';
set local role kestrel_web;
do $$ begin
  if exists (select 1 from app.bot_senders('email', 'bob@other.test')) then raise exception 'FAIL 21x: a former member or a deleted workspace matched'; end if;
end $$;
reset role;
do $$ begin
  if has_table_privilege('kestrel_ingest', 'app.bot_messages', 'insert')
     or not has_column_privilege('kestrel_ingest', 'app.bot_messages', 'raw_input', 'update')
     or has_column_privilege('kestrel_ingest', 'app.bot_messages', 'status', 'update')
    then raise exception 'FAIL 21y: the ingest role may only clear raw_input'; end if;
end $$;

-- K-180: a source-key prefix match uses an index whatever the database's collation is.
set local enable_seqscan = off;
do $$ declare line text; found boolean := false; begin
  for line in execute 'explain select source_key from core.votes where source_key like ''nj-njleg:222:%''' loop
    if line like '%votes_source_key_prefix%' then found := true; end if;
  end loop;
  if not found then raise exception 'FAIL 22: a source_key prefix lookup does not use votes_source_key_prefix'; end if;
end $$;
set local enable_seqscan = on;

-- K-302: a person's other names. Only the normalizer writes them; a closed set of sources; a
-- deleted person takes them along.
do $$ begin
  if not has_table_privilege('kestrel_normalizer', 'core.person_other_names', 'insert')
     or not has_table_privilege('kestrel_normalizer', 'core.person_other_names', 'delete')
    then raise exception 'FAIL 23a: the normalizer cannot write core.person_other_names'; end if;
  if has_table_privilege('kestrel_web', 'core.person_other_names', 'insert')
     or has_table_privilege('kestrel_web', 'core.person_other_names', 'delete')
     or not has_table_privilege('kestrel_web', 'core.person_other_names', 'select')
    then raise exception 'FAIL 23b: the web role must only read core.person_other_names'; end if;
end $$;
insert into core.people (id,full_name,sort_name) values ('00000000-0000-7000-8000-0000000023a1','Rafy Santos','Santos, Rafy');
insert into core.person_other_names (person_id,name,source) values ('00000000-0000-7000-8000-0000000023a1','Rafael Santos Ortiz','profile_url');
do $$ begin
  begin
    insert into core.person_other_names (person_id,name,source) values ('00000000-0000-7000-8000-0000000023a1','R. Santos','wikipedia');
    raise exception 'FAIL 23c: an other name from an unknown source';
  exception when check_violation then null; end;
end $$;
delete from core.people where id = '00000000-0000-7000-8000-0000000023a1';
do $$ begin
  if exists (select 1 from core.person_other_names where person_id = '00000000-0000-7000-8000-0000000023a1')
    then raise exception 'FAIL 23d: a deleted person left other names'; end if;
end $$;
rollback;

-- K-453: each dashboard figure for each bill-type group other than "All". Only ML jobs write it;
-- the web reads it. A closed set of groups and of bill measures; one row per key; a recounted
-- panel takes its rows along. docs/decisions/0509-dashboard-bill-type-filter.md
begin;
do $$ begin
  if not has_table_privilege('kestrel_ml', 'ml.dashboard_type_figures', 'insert')
     or not has_table_privilege('kestrel_ml', 'ml.dashboard_type_figures', 'delete')
    then raise exception 'FAIL 24a: the ML role cannot write ml.dashboard_type_figures'; end if;
  if has_table_privilege('kestrel_web', 'ml.dashboard_type_figures', 'insert')
     or has_table_privilege('kestrel_web', 'ml.dashboard_type_figures', 'update')
     or has_table_privilege('kestrel_web', 'ml.dashboard_type_figures', 'delete')
     or not has_table_privilege('kestrel_web', 'ml.dashboard_type_figures', 'select')
    then raise exception 'FAIL 24b: the web role must only read ml.dashboard_type_figures'; end if;
end $$;
insert into core.jurisdictions values ('ocd-jurisdiction/country:us/state:wa/government','state','Washington','wa','53','America/Los_Angeles','Washington State Legislature',null);
insert into ml.dashboard_panels (scope, panel, jurisdiction_id, computed_at)
  values ('wa', 'summary', 'ocd-jurisdiction/country:us/state:wa/government', now());
insert into ml.dashboard_type_figures (id, scope, panel, bill_type, chamber_id, grp, label, measure, value, bill_ids, ord)
  values ('00000000-0000-7000-8000-0000000024a1', 'wa', 'summary', 'resolutions', null, '*', 'Bills this session', 'introduced', 3, '{}', 0);
do $$ begin
  begin
    insert into ml.dashboard_type_figures (id, scope, panel, bill_type, chamber_id, grp, label, measure, value, bill_ids, ord)
      values ('00000000-0000-7000-8000-0000000024a2', 'wa', 'summary', 'all', null, '*', 'x', 'introduced', 1, '{}', 0);
    raise exception 'FAIL 24c: a type figure for "All", which ml.dashboard_figures holds';
  exception when check_violation then null; end;
  begin
    insert into ml.dashboard_type_figures (id, scope, panel, bill_type, chamber_id, grp, label, measure, value, bill_ids, ord)
      values ('00000000-0000-7000-8000-0000000024a3', 'wa', 'summary', 'bills', null, '*', 'x', 'seats', 1, '{}', 0);
    raise exception 'FAIL 24d: a type figure for seats, which count no bills';
  exception when check_violation then null; end;
  begin
    insert into ml.dashboard_type_figures (id, scope, panel, bill_type, chamber_id, grp, label, measure, value, bill_ids, ord)
      values ('00000000-0000-7000-8000-0000000024a4', 'wa', 'summary', 'resolutions', null, '*', 'x', 'introduced', 4, '{}', 1);
    raise exception 'FAIL 24e: two rows for one key (a null chamber is one key)';
  exception when unique_violation then null; end;
  if (select type_figures from ml.district_shapes limit 0) is not null
     or (select column_default from information_schema.columns
          where table_schema = 'ml' and table_name = 'district_shapes' and column_name = 'type_figures') <> '''{}''::jsonb'
    then raise exception 'FAIL 24f: district_shapes.type_figures does not default to an empty object'; end if;
end $$;
delete from ml.dashboard_panels where scope = 'wa' and panel = 'summary';
do $$ begin
  if exists (select 1 from ml.dashboard_type_figures where scope = 'wa')
    then raise exception 'FAIL 24g: a deleted panel left its type figures'; end if;
end $$;
rollback;

-- 25. Bring-your-own-model answers (K-700, decision 0681): anyone reads a done public answer; an
-- on-device answer is its owner's alone, never another user's or a signed-out reader's; the log is
-- each user's own; the web role never deletes and bumps the served count only through app.ai_served.
begin;
insert into core.jurisdictions values ('ocd-jurisdiction/country:us/state:wa/government','state','Washington','wa','53','America/Los_Angeles','Washington State Legislature',null) on conflict do nothing;
insert into core.sessions (id,jurisdiction_id,identifier,name,kind,bill_numbering) values
  ('00000000-0000-7000-8000-000000000001','ocd-jurisdiction/country:us/state:wa/government','2025-2026','2025-26','biennium',true) on conflict do nothing;
insert into core.bills (id,jurisdiction_id,session_id,bill_type,base_number,identifier,title,stage,content_hash,changed_at) values
  ('00000000-0000-7000-8000-0000000000b1','ocd-jurisdiction/country:us/state:wa/government','00000000-0000-7000-8000-000000000001','HB',1000,'HB 1000','A','introduced','\x00',now()) on conflict do nothing;
insert into core.bill_versions (id, bill_id, source_version_key, version_label, ordinal, url) values
  ('00000000-0000-7000-8000-0000000025f1', '00000000-0000-7000-8000-0000000000b1', 'k700-a', 'Original', 1, 'https://example.test/k700');
insert into app.users (id,auth_user_id,email) values
  ('00000000-0000-7000-8000-00000000a11c','u_a','alice@firm.test'),
  ('00000000-0000-7000-8000-000000000b0b','u_b','bob@other.test') on conflict do nothing;
set local role kestrel_web;
-- 25a. Alice stores a key's answer (public), a claim in flight (public), and an on-device answer (private).
select set_config('app.user_id','00000000-0000-7000-8000-00000000a11c',true);
insert into app.ai_outputs (id, cache_key, bill_id, version_id, task, audience, length, format, language, preset_version,
  provider, mode, model, prompt_template, text_sha256, input_chars, text_chars, body, status, claimed_at, visibility, owner_user_id) values
  ('00000000-0000-7000-8000-0000000025a1', repeat('a', 64), '00000000-0000-7000-8000-0000000000b1', '00000000-0000-7000-8000-0000000025f1',
   'summary', 'public', 'words_100', 'paragraph', 'en', 'p1', 'anthropic', 'byok', 'claude-x', 't', repeat('0', 64), 10, 10, 'public answer', 'done', null, 'public', null),
  ('00000000-0000-7000-8000-0000000025a2', repeat('b', 64), '00000000-0000-7000-8000-0000000000b1', '00000000-0000-7000-8000-0000000025f1',
   'summary', 'public', 'words_100', 'paragraph', 'en', 'p1', 'openai', 'byok', 'gpt-x', 't', repeat('0', 64), 10, 10, '', 'pending', now() - interval '5 minutes', 'public', null),
  ('00000000-0000-7000-8000-0000000025a3', repeat('c', 64), '00000000-0000-7000-8000-0000000000b1', '00000000-0000-7000-8000-0000000025f1',
   'summary', 'public', 'words_100', 'paragraph', 'en', 'p1', 'on_device', 'on_device', 'nano', 't', repeat('0', 64), 10, 10, 'private answer', 'done', null, 'private',
   '00000000-0000-7000-8000-00000000a11c');
insert into app.ai_generations (user_id, output_id, provider, model, task, status) values
  ('00000000-0000-7000-8000-00000000a11c', '00000000-0000-7000-8000-0000000025a3', 'on_device', 'nano', 'summary', 'done');
do $$ begin
  if (select count(*) from app.ai_outputs) <> 3 then raise exception 'FAIL 25a: Alice sees % answers', (select count(*) from app.ai_outputs); end if;
  if (select count(*) from app.ai_generations) <> 1 then raise exception 'FAIL 25a2: Alice does not see her log'; end if;
end $$;
-- 25b. A signed-out reader sees only the done public answer: no claim, no private answer, no log.
select set_config('app.user_id','',true);
do $$ begin
  if (select array_agg(id) from app.ai_outputs) is distinct from array['00000000-0000-7000-8000-0000000025a1'::uuid]
    then raise exception 'FAIL 25b: a signed-out reader sees %', (select array_agg(id) from app.ai_outputs); end if;
  if (select count(*) from app.ai_generations) <> 0 then raise exception 'FAIL 25b2: a signed-out reader sees the log'; end if;
end $$;
-- 25c. A signed-out reader cannot store an answer.
do $$ begin
  begin
    insert into app.ai_outputs (cache_key, bill_id, version_id, task, audience, length, format, language, preset_version,
      provider, mode, model, prompt_template, text_sha256, input_chars, text_chars, status, claimed_at, visibility) values
      (repeat('d', 64), '00000000-0000-7000-8000-0000000000b1', '00000000-0000-7000-8000-0000000025f1', 'summary', 'public', 'words_100',
       'paragraph', 'en', 'p1', 'anthropic', 'byok', 'm', 't', repeat('0', 64), 1, 1, 'pending', now(), 'public');
    raise exception 'FAIL 25c: a signed-out reader stored an answer';
  exception when insufficient_privilege then null; end;
end $$;
-- 25d. Bob sees the public answer and the public claim, never Alice's private answer or her log.
select set_config('app.user_id','00000000-0000-7000-8000-000000000b0b',true);
do $$ begin
  if exists (select 1 from app.ai_outputs where visibility = 'private') then raise exception 'FAIL 25d: Bob sees a private answer'; end if;
  if (select count(*) from app.ai_outputs) <> 2 then raise exception 'FAIL 25d2: Bob sees % answers', (select count(*) from app.ai_outputs); end if;
  if (select count(*) from app.ai_generations) <> 0 then raise exception 'FAIL 25d3: Bob sees Alice''s log'; end if;
end $$;
-- 25e. Bob cannot store a private answer as Alice, log as Alice, or change her private answer.
do $$ begin
  begin
    insert into app.ai_outputs (cache_key, bill_id, version_id, task, audience, length, format, language, preset_version,
      provider, mode, model, prompt_template, text_sha256, input_chars, text_chars, status, visibility, owner_user_id) values
      (repeat('e', 64), '00000000-0000-7000-8000-0000000000b1', '00000000-0000-7000-8000-0000000025f1', 'summary', 'public', 'words_100',
       'paragraph', 'en', 'p1', 'on_device', 'on_device', 'nano', 't', repeat('0', 64), 1, 1, 'done', 'private', '00000000-0000-7000-8000-00000000a11c');
    raise exception 'FAIL 25e: Bob stored a private answer for Alice';
  exception when insufficient_privilege then null; end;
  begin
    insert into app.ai_generations (user_id, provider, model, task, status) values
      ('00000000-0000-7000-8000-00000000a11c', 'openai', 'm', 'summary', 'done');
    raise exception 'FAIL 25e2: Bob logged as Alice';
  exception when insufficient_privilege then null; end;
  update app.ai_outputs set body = 'changed' where id = '00000000-0000-7000-8000-0000000025a3';
  if found then raise exception 'FAIL 25e3: Bob changed Alice''s private answer'; end if;
  -- A finished public answer is shared with every reader, so no signed-in user may rewrite it.
  update app.ai_outputs set body = 'changed' where id = '00000000-0000-7000-8000-0000000025a1';
  if found then raise exception 'FAIL 25e4: Bob rewrote a finished public answer'; end if;
end $$;
-- 25f. A stale claim is taken over by the next request (the claim the generate route makes).
do $$ declare got uuid; begin
  insert into app.ai_outputs (cache_key, bill_id, version_id, task, audience, length, format, language, preset_version,
    provider, mode, model, prompt_template, text_sha256, input_chars, text_chars, status, claimed_at, visibility) values
    (repeat('b', 64), '00000000-0000-7000-8000-0000000000b1', '00000000-0000-7000-8000-0000000025f1', 'summary', 'public', 'words_100',
     'paragraph', 'en', 'p1', 'openai', 'byok', 'gpt-x', 't', repeat('0', 64), 10, 10, 'pending', now(), 'public')
  on conflict (cache_key) do update set claimed_at = excluded.claimed_at, status = 'pending'
    where ai_outputs.status = 'failed' or ai_outputs.claimed_at < now() - interval '90 seconds'
  returning id into got;
  if got is distinct from '00000000-0000-7000-8000-0000000025a2' then raise exception 'FAIL 25f: the stale claim was not taken over'; end if;
end $$;
-- 25g. The web role never deletes an answer or sets the served count itself.
do $$ begin
  begin delete from app.ai_outputs; raise exception 'FAIL 25g: web deleted answers';
  exception when insufficient_privilege then null; end;
  begin update app.ai_outputs set served_count = 99; raise exception 'FAIL 25g2: web set the served count';
  exception when insufficient_privilege then null; end;
  begin delete from app.ai_generations; raise exception 'FAIL 25g3: web deleted the log';
  exception when insufficient_privilege then null; end;
end $$;
-- 25h. A signed-out reader's served bump counts the public answer only, never a private one.
select set_config('app.user_id','',true);
select app.ai_served(array['00000000-0000-7000-8000-0000000025a1', '00000000-0000-7000-8000-0000000025a3']::uuid[]);
reset role;
do $$ begin
  if (select served_count from app.ai_outputs where id = '00000000-0000-7000-8000-0000000025a1') <> 1
    then raise exception 'FAIL 25h: the public answer was not counted'; end if;
  if (select served_count from app.ai_outputs where id = '00000000-0000-7000-8000-0000000025a3') <> 0
    then raise exception 'FAIL 25h2: a signed-out reader counted a private answer'; end if;
end $$;
-- 25i. A key's answer is always public with no owner; an on-device answer always private with one.
do $$ begin
  begin
    insert into app.ai_outputs (cache_key, bill_id, version_id, task, audience, length, format, language, preset_version,
      provider, mode, model, prompt_template, text_sha256, input_chars, text_chars, status, visibility, owner_user_id) values
      (repeat('f', 64), '00000000-0000-7000-8000-0000000000b1', '00000000-0000-7000-8000-0000000025f1', 'summary', 'public', 'words_100',
       'paragraph', 'en', 'p1', 'anthropic', 'byok', 'm', 't', repeat('0', 64), 1, 1, 'done', 'private', '00000000-0000-7000-8000-00000000a11c');
    raise exception 'FAIL 25i: a private key answer';
  exception when check_violation then null; end;
  begin
    insert into app.ai_outputs (cache_key, bill_id, version_id, task, audience, length, format, language, preset_version,
      provider, mode, model, prompt_template, text_sha256, input_chars, text_chars, status, visibility) values
      (repeat('f', 64), '00000000-0000-7000-8000-0000000000b1', '00000000-0000-7000-8000-0000000025f1', 'summary', 'public', 'words_100',
       'paragraph', 'en', 'p1', 'on_device', 'on_device', 'm', 't', repeat('0', 64), 1, 1, 'done', 'public');
    raise exception 'FAIL 25i2: a public on-device answer';
  exception when check_violation then null; end;
end $$;
rollback;

-- 26. AI answers about subjects beyond bill versions (K-725, decision 0702): a public subject
-- answer reads like a bill's; a subject has an id and facts and no bill; a workspace answer is read
-- only by the workspace's members, a client guest reads only their own client's, and only members
-- may write one; an on-device workspace answer stays its owner's.
begin;
insert into core.jurisdictions values ('ocd-jurisdiction/country:us/state:wa/government','state','Washington','wa','53','America/Los_Angeles','Washington State Legislature',null) on conflict do nothing;
insert into core.sessions (id,jurisdiction_id,identifier,name,kind,bill_numbering) values
  ('00000000-0000-7000-8000-000000000001','ocd-jurisdiction/country:us/state:wa/government','2025-2026','2025-26','biennium',true) on conflict do nothing;
insert into core.bills (id,jurisdiction_id,session_id,bill_type,base_number,identifier,title,stage,content_hash,changed_at) values
  ('00000000-0000-7000-8000-0000000000b1','ocd-jurisdiction/country:us/state:wa/government','00000000-0000-7000-8000-000000000001','HB',1000,'HB 1000','A','introduced','\x00',now()) on conflict do nothing;
insert into core.bill_versions (id, bill_id, source_version_key, version_label, ordinal, url) values
  ('00000000-0000-7000-8000-0000000026f1', '00000000-0000-7000-8000-0000000000b1', 'k725-a', 'Original', 1, 'https://example.test/k725');
insert into app.users (id,auth_user_id,email) values
  ('00000000-0000-7000-8000-00000000a11c','u_a','alice@firm.test'),
  ('00000000-0000-7000-8000-000000000b0b','u_b','bob@other.test'),
  ('00000000-0000-7000-8000-00000000917a','u_g','gina@client.test'),
  ('00000000-0000-7000-8000-000000000c4c','u_c','carl@client.test') on conflict do nothing;
insert into app.workspaces (id,slug,name,plan,created_by) values
  ('00000000-0000-7000-8000-0000000000e1','w1','Firm','firm','00000000-0000-7000-8000-00000000a11c'),
  ('00000000-0000-7000-8000-0000000000e2','w2','Other','team','00000000-0000-7000-8000-000000000b0b');
insert into app.clients (id,workspace_id,name) values
  ('00000000-0000-7000-8000-0000000000c1','00000000-0000-7000-8000-0000000000e1','Client One'),
  ('00000000-0000-7000-8000-0000000000c2','00000000-0000-7000-8000-0000000000e1','Client Two');
insert into app.memberships (user_id,workspace_id,role,client_id) values
  ('00000000-0000-7000-8000-00000000a11c','00000000-0000-7000-8000-0000000000e1','editor',null),
  ('00000000-0000-7000-8000-000000000b0b','00000000-0000-7000-8000-0000000000e2','owner',null),
  ('00000000-0000-7000-8000-00000000917a','00000000-0000-7000-8000-0000000000e1','guest','00000000-0000-7000-8000-0000000000c1'),
  ('00000000-0000-7000-8000-000000000c4c','00000000-0000-7000-8000-0000000000e1','guest','00000000-0000-7000-8000-0000000000c2');
set local role kestrel_web;
-- 26a. Alice stores a public answer about a person, and three workspace briefs in w1: one for the
-- whole workspace, one for each client.
select set_config('app.user_id','00000000-0000-7000-8000-00000000a11c',true);
insert into app.ai_outputs (id, cache_key, subject_kind, subject_id, facts_sha256, facts_as_of, facts, task, audience, length, format,
  language, preset_version, provider, mode, model, prompt_template, text_sha256, input_chars, text_chars, body, status,
  visibility, workspace_id, client_id, owner_user_id) values
  ('00000000-0000-7000-8000-0000000026a1', repeat('1', 64), 'person', '00000000-0000-7000-8000-0000000026e1', repeat('f', 64), now(),
   '[{"text": "Party: Democratic", "href": "/people/00000000-0000-7000-8000-0000000026e1"}]'::jsonb,
   'person_profile', 'public', 'words_100', 'paragraph', 'en', 's1', 'anthropic', 'byok', 'claude-x', 't', repeat('f', 64), 10, 10,
   'person answer', 'done', 'public', null, null, null),
  ('00000000-0000-7000-8000-0000000026a2', repeat('2', 64), 'ws_insights', '00000000-0000-7000-8000-0000000000e1', repeat('f', 64), now(), null,
   'ws_brief', 'public', 'words_100', 'paragraph', 'en', 's1', 'anthropic', 'byok', 'claude-x', 't', repeat('f', 64), 10, 10,
   'firm brief', 'done', 'workspace', '00000000-0000-7000-8000-0000000000e1', null, null),
  ('00000000-0000-7000-8000-0000000026a3', repeat('3', 64), 'ws_insights', '00000000-0000-7000-8000-0000000000e1', repeat('f', 64), now(), null,
   'ws_brief', 'public', 'words_100', 'paragraph', 'en', 's1', 'anthropic', 'byok', 'claude-x', 't', repeat('f', 64), 10, 10,
   'client one brief', 'done', 'workspace', '00000000-0000-7000-8000-0000000000e1', '00000000-0000-7000-8000-0000000000c1', null),
  ('00000000-0000-7000-8000-0000000026a4', repeat('4', 64), 'ws_insights', '00000000-0000-7000-8000-0000000000e1', repeat('f', 64), now(), null,
   'ws_brief', 'public', 'words_100', 'paragraph', 'en', 's1', 'anthropic', 'byok', 'claude-x', 't', repeat('f', 64), 10, 10,
   'client two brief', 'done', 'workspace', '00000000-0000-7000-8000-0000000000e1', '00000000-0000-7000-8000-0000000000c2', null),
  ('00000000-0000-7000-8000-0000000026a5', repeat('5', 64), 'ws_insights', '00000000-0000-7000-8000-0000000000e1', repeat('f', 64), now(), null,
   'ws_brief', 'public', 'words_100', 'paragraph', 'en', 's1', 'on_device', 'on_device', 'nano', 't', repeat('f', 64), 10, 10,
   'alice on-device brief', 'done', 'workspace', '00000000-0000-7000-8000-0000000000e1', null, '00000000-0000-7000-8000-00000000a11c');
insert into app.ai_generations (user_id, provider, model, task, status, subject_kind) values
  ('00000000-0000-7000-8000-00000000a11c', 'anthropic', 'claude-x', 'person_profile', 'done', 'person');
do $$ begin
  if (select count(*) from app.ai_outputs where workspace_id is not null) <> 4
    then raise exception 'FAIL 26a: Alice sees % of her workspace''s answers', (select count(*) from app.ai_outputs where workspace_id is not null); end if;
  if (select facts->0->>'href' from app.ai_outputs where id = '00000000-0000-7000-8000-0000000026a1')
    is distinct from '/people/00000000-0000-7000-8000-0000000026e1'
    then raise exception 'FAIL 26a2: the answer lost the facts'' links'; end if;
  if (select facts from app.ai_outputs where id = '00000000-0000-7000-8000-0000000026a2') is not null
    then raise exception 'FAIL 26a3: an answer kept facts it was not given'; end if;
end $$;
-- 26b. A signed-out reader sees the person answer and no workspace answer.
select set_config('app.user_id','',true);
do $$ begin
  if not exists (select 1 from app.ai_outputs where id = '00000000-0000-7000-8000-0000000026a1')
    then raise exception 'FAIL 26b: a signed-out reader cannot read a public person answer'; end if;
  if exists (select 1 from app.ai_outputs where visibility = 'workspace')
    then raise exception 'FAIL 26b2: a signed-out reader sees a workspace answer'; end if;
end $$;
-- 26c. Bob, in another workspace, sees no workspace answer and cannot write one into w1.
select set_config('app.user_id','00000000-0000-7000-8000-000000000b0b',true);
do $$ begin
  if exists (select 1 from app.ai_outputs where visibility = 'workspace')
    then raise exception 'FAIL 26c: a non-member sees a workspace answer'; end if;
  begin
    insert into app.ai_outputs (cache_key, subject_kind, subject_id, facts_sha256, task, audience, length, format, language,
      preset_version, provider, mode, model, prompt_template, text_sha256, input_chars, text_chars, status, claimed_at,
      visibility, workspace_id) values
      (repeat('6', 64), 'ws_insights', '00000000-0000-7000-8000-0000000000e1', repeat('f', 64), 'ws_brief', 'public', 'words_100',
       'paragraph', 'en', 's1', 'anthropic', 'byok', 'm', 't', repeat('f', 64), 1, 1, 'pending', now(), 'workspace',
       '00000000-0000-7000-8000-0000000000e1');
    raise exception 'FAIL 26c2: a non-member wrote a workspace answer';
  exception when insufficient_privilege then null; end;
end $$;
-- 26d. Gina, client one's guest, sees only client one's brief: not the firm-wide one, not client
-- two's, not Alice's on-device one.
select set_config('app.user_id','00000000-0000-7000-8000-00000000917a',true);
do $$ begin
  if (select array_agg(id) from app.ai_outputs where visibility = 'workspace') is distinct from array['00000000-0000-7000-8000-0000000026a3'::uuid]
    then raise exception 'FAIL 26d: client one''s guest sees %', (select array_agg(id) from app.ai_outputs where visibility = 'workspace'); end if;
  -- She may write her own client's brief, never a firm-wide one or another client's.
  insert into app.ai_outputs (cache_key, subject_kind, subject_id, facts_sha256, task, audience, length, format, language,
    preset_version, provider, mode, model, prompt_template, text_sha256, input_chars, text_chars, status, claimed_at,
    visibility, workspace_id, client_id) values
    (repeat('7', 64), 'ws_insights', '00000000-0000-7000-8000-0000000000e1', repeat('f', 64), 'ws_brief', 'staff', 'words_100',
     'paragraph', 'en', 's1', 'anthropic', 'byok', 'm', 't', repeat('f', 64), 1, 1, 'pending', now(), 'workspace',
     '00000000-0000-7000-8000-0000000000e1', '00000000-0000-7000-8000-0000000000c1');
  begin
    insert into app.ai_outputs (cache_key, subject_kind, subject_id, facts_sha256, task, audience, length, format, language,
      preset_version, provider, mode, model, prompt_template, text_sha256, input_chars, text_chars, status, claimed_at,
      visibility, workspace_id, client_id) values
      (repeat('8', 64), 'ws_insights', '00000000-0000-7000-8000-0000000000e1', repeat('f', 64), 'ws_brief', 'staff', 'words_100',
       'paragraph', 'en', 's1', 'anthropic', 'byok', 'm', 't', repeat('f', 64), 1, 1, 'pending', now(), 'workspace',
       '00000000-0000-7000-8000-0000000000e1', null);
    raise exception 'FAIL 26d2: a guest wrote a firm-wide answer';
  exception when insufficient_privilege then null; end;
  begin
    insert into app.ai_outputs (cache_key, subject_kind, subject_id, facts_sha256, task, audience, length, format, language,
      preset_version, provider, mode, model, prompt_template, text_sha256, input_chars, text_chars, status, claimed_at,
      visibility, workspace_id, client_id) values
      (repeat('9', 64), 'ws_insights', '00000000-0000-7000-8000-0000000000e1', repeat('f', 64), 'ws_brief', 'staff', 'words_100',
       'paragraph', 'en', 's1', 'anthropic', 'byok', 'm', 't', repeat('f', 64), 1, 1, 'pending', now(), 'workspace',
       '00000000-0000-7000-8000-0000000000e1', '00000000-0000-7000-8000-0000000000c2');
    raise exception 'FAIL 26d3: a guest wrote another client''s answer';
  exception when insufficient_privilege then null; end;
  -- A done brief is shared, so no member rewrites it.
  update app.ai_outputs set body = 'changed' where id = '00000000-0000-7000-8000-0000000026a3';
  if found then raise exception 'FAIL 26d4: a guest rewrote a finished brief'; end if;
end $$;
-- 26e. Carl, client two's guest, sees only client two's brief.
select set_config('app.user_id','00000000-0000-7000-8000-000000000c4c',true);
do $$ begin
  if (select array_agg(id) from app.ai_outputs where visibility = 'workspace' and status = 'done') is distinct from array['00000000-0000-7000-8000-0000000026a4'::uuid]
    then raise exception 'FAIL 26e: client two''s guest sees %', (select array_agg(id) from app.ai_outputs where visibility = 'workspace' and status = 'done'); end if;
end $$;
-- 26f. The served count moves only for answers the caller may read.
select set_config('app.user_id','00000000-0000-7000-8000-000000000b0b',true);
select app.ai_served(array['00000000-0000-7000-8000-0000000026a2', '00000000-0000-7000-8000-0000000026a1']::uuid[]);
select set_config('app.user_id','00000000-0000-7000-8000-00000000917a',true);
select app.ai_served(array['00000000-0000-7000-8000-0000000026a3', '00000000-0000-7000-8000-0000000026a4', '00000000-0000-7000-8000-0000000026a5']::uuid[]);
-- 26g. The log keeps each attempt's subject kind.
select set_config('app.user_id','00000000-0000-7000-8000-00000000a11c',true);
do $$ begin
  if (select subject_kind from app.ai_generations where task = 'person_profile') is distinct from 'person'
    then raise exception 'FAIL 26g: the log lost the subject kind'; end if;
end $$;
reset role;
do $$ begin
  if (select served_count from app.ai_outputs where id = '00000000-0000-7000-8000-0000000026a1') <> 1
    then raise exception 'FAIL 26f: the public person answer was not counted'; end if;
  if (select served_count from app.ai_outputs where id = '00000000-0000-7000-8000-0000000026a2') <> 0
    then raise exception 'FAIL 26f2: a non-member counted a workspace answer'; end if;
  if (select served_count from app.ai_outputs where id = '00000000-0000-7000-8000-0000000026a3') <> 1
    then raise exception 'FAIL 26f3: a guest''s own client brief was not counted'; end if;
  if (select sum(served_count) from app.ai_outputs where id in ('00000000-0000-7000-8000-0000000026a4', '00000000-0000-7000-8000-0000000026a5')) <> 0
    then raise exception 'FAIL 26f4: a guest counted an answer she may not read'; end if;
end $$;
-- 26h. The shape: a subject has an id and facts and no bill; a bill version has its bill and no id;
-- only workspace insights are workspace answers, and those always name their workspace.
do $$ begin
  begin
    insert into app.ai_outputs (cache_key, subject_kind, subject_id, task, audience, length, format, language, preset_version,
      provider, mode, model, prompt_template, text_sha256, input_chars, text_chars, status, visibility) values
      (repeat('a', 64), 'person', 'p1', 'person_profile', 'public', 'words_100', 'paragraph', 'en', 's1', 'anthropic', 'byok',
       'm', 't', repeat('f', 64), 1, 1, 'done', 'public');
    raise exception 'FAIL 26h: a subject answer with no facts hash';
  exception when check_violation then null; end;
  begin
    insert into app.ai_outputs (cache_key, subject_kind, subject_id, facts_sha256, bill_id, version_id, task, audience, length,
      format, language, preset_version, provider, mode, model, prompt_template, text_sha256, input_chars, text_chars, status,
      visibility) values
      (repeat('a', 64), 'person', 'p1', repeat('f', 64), '00000000-0000-7000-8000-0000000000b1', '00000000-0000-7000-8000-0000000026f1',
       'person_profile', 'public', 'words_100', 'paragraph', 'en', 's1', 'anthropic', 'byok', 'm', 't', repeat('f', 64), 1, 1,
       'done', 'public');
    raise exception 'FAIL 26h2: a subject answer that names a bill';
  exception when check_violation then null; end;
  begin
    insert into app.ai_outputs (cache_key, task, audience, length, format, language, preset_version,
      provider, mode, model, prompt_template, text_sha256, input_chars, text_chars, status, visibility) values
      (repeat('a', 64), 'summary', 'public', 'words_100', 'paragraph', 'en', 'p1', 'anthropic', 'byok', 'm', 't', repeat('0', 64),
       1, 1, 'done', 'public');
    raise exception 'FAIL 26h3: a bill answer with no bill';
  exception when check_violation then null; end;
  begin
    insert into app.ai_outputs (cache_key, subject_kind, subject_id, facts_sha256, task, audience, length, format, language,
      preset_version, provider, mode, model, prompt_template, text_sha256, input_chars, text_chars, status, visibility) values
      (repeat('a', 64), 'ws_insights', 'w', repeat('f', 64), 'ws_brief', 'public', 'words_100', 'paragraph', 'en', 's1',
       'anthropic', 'byok', 'm', 't', repeat('f', 64), 1, 1, 'done', 'workspace');
    raise exception 'FAIL 26h4: a workspace answer with no workspace';
  exception when check_violation then null; end;
  begin
    insert into app.ai_outputs (cache_key, subject_kind, subject_id, facts_sha256, task, audience, length, format, language,
      preset_version, provider, mode, model, prompt_template, text_sha256, input_chars, text_chars, status, visibility) values
      (repeat('a', 64), 'ws_insights', 'w', repeat('f', 64), 'ws_brief', 'public', 'words_100', 'paragraph', 'en', 's1',
       'anthropic', 'byok', 'm', 't', repeat('f', 64), 1, 1, 'done', 'public');
    raise exception 'FAIL 26h5: a public workspace insights answer';
  exception when check_violation then null; end;
  begin
    insert into app.ai_outputs (cache_key, subject_kind, subject_id, facts_sha256, task, audience, length, format, language,
      preset_version, provider, mode, model, prompt_template, text_sha256, input_chars, text_chars, status, visibility,
      workspace_id) values
      (repeat('a', 64), 'person', 'p1', repeat('f', 64), 'person_profile', 'public', 'words_100', 'paragraph', 'en', 's1',
       'anthropic', 'byok', 'm', 't', repeat('f', 64), 1, 1, 'done', 'public', '00000000-0000-7000-8000-0000000000e1');
    raise exception 'FAIL 26h6: a public answer tied to a workspace';
  exception when check_violation then null; end;
  begin
    insert into app.ai_generations (user_id, provider, model, task, status, subject_kind) values
      ('00000000-0000-7000-8000-00000000a11c', 'openai', 'm', 'summary', 'done', 'statute');
    raise exception 'FAIL 26h7: a log row for an unknown subject kind';
  exception when check_violation then null; end;
end $$;
-- 26i. The assistant's turn is a logged task, and a task outside the closed list is refused.
do $$ begin
  insert into app.ai_generations (user_id, provider, model, task, status)
    values ('00000000-0000-7000-8000-00000000a11c', 'anthropic', 'm', 'assistant_turn', 'failed');
  begin
    insert into app.ai_generations (user_id, provider, model, task, status)
      values ('00000000-0000-7000-8000-00000000a11c', 'anthropic', 'm', 'not_a_task', 'failed');
    raise exception 'FAIL 26i2: a log row for an unknown task';
  exception when check_violation then null; end;
end $$;
rollback;

\echo 'All schema tests passed'

-- 27. Saved assistant chats (K-743, decision 0728): a thread is its user's alone; a thread that
-- used workspace data stays visible only while the user is a member (a guest, that client's guest);
-- messages follow their thread; leaving a workspace or client hides the rows; delete cascades; the
-- shape checks refuse a bad title, body, role, provider, mode, or a client without a workspace.
begin;
insert into app.users (id,auth_user_id,email) values
  ('00000000-0000-7000-8000-0000000027a0','u_27a','alice27@firm.test'),
  ('00000000-0000-7000-8000-0000000027b0','u_27b','bob27@other.test'),
  ('00000000-0000-7000-8000-0000000027c0','u_27c','gina27@client.test'),
  ('00000000-0000-7000-8000-0000000027d0','u_27d','carl27@client.test');
insert into app.workspaces (id,slug,name,plan,created_by) values
  ('00000000-0000-7000-8000-0000000027e1','w27','Firm 27','firm','00000000-0000-7000-8000-0000000027a0');
insert into app.clients (id,workspace_id,name) values
  ('00000000-0000-7000-8000-0000000027c1','00000000-0000-7000-8000-0000000027e1','Client One 27'),
  ('00000000-0000-7000-8000-0000000027c2','00000000-0000-7000-8000-0000000027e1','Client Two 27');
insert into app.memberships (user_id,workspace_id,role,client_id) values
  ('00000000-0000-7000-8000-0000000027a0','00000000-0000-7000-8000-0000000027e1','owner',null),
  ('00000000-0000-7000-8000-0000000027c0','00000000-0000-7000-8000-0000000027e1','guest','00000000-0000-7000-8000-0000000027c1'),
  ('00000000-0000-7000-8000-0000000027d0','00000000-0000-7000-8000-0000000027e1','guest','00000000-0000-7000-8000-0000000027c2');
set local role kestrel_web;
-- 27a. Alice stores a personal thread, a workspace thread, and a client-one thread, with messages.
select set_config('app.user_id','00000000-0000-7000-8000-0000000027a0',true);
insert into app.ai_threads (id,user_id,title,workspace_id,client_id) values
  ('00000000-0000-7000-8000-0000000027a1','00000000-0000-7000-8000-0000000027a0','Personal',null,null),
  ('00000000-0000-7000-8000-0000000027a2','00000000-0000-7000-8000-0000000027a0','Workspace','00000000-0000-7000-8000-0000000027e1',null),
  ('00000000-0000-7000-8000-0000000027a3','00000000-0000-7000-8000-0000000027a0','Client one','00000000-0000-7000-8000-0000000027e1','00000000-0000-7000-8000-0000000027c1');
insert into app.ai_messages (id,thread_id,user_id,role,body,provider,model,mode) values
  ('00000000-0000-7000-8000-0000000027b1','00000000-0000-7000-8000-0000000027a1','00000000-0000-7000-8000-0000000027a0','user','What moved?','anthropic','m','byok'),
  ('00000000-0000-7000-8000-0000000027b2','00000000-0000-7000-8000-0000000027a2','00000000-0000-7000-8000-0000000027a0','assistant','HB 1000 moved.','anthropic','m','byok');
do $$ begin
  if (select count(*) from app.ai_threads) <> 3 then raise exception 'FAIL 27a: Alice sees % threads', (select count(*) from app.ai_threads); end if;
  if (select count(*) from app.ai_messages) <> 2 then raise exception 'FAIL 27a2: Alice sees % messages', (select count(*) from app.ai_messages); end if;
end $$;
-- 27b. Bob stores his own thread; Alice never sees it and Bob never sees Alice's.
select set_config('app.user_id','00000000-0000-7000-8000-0000000027b0',true);
insert into app.ai_threads (id,user_id,title) values
  ('00000000-0000-7000-8000-0000000027a4','00000000-0000-7000-8000-0000000027b0','Bob personal');
insert into app.ai_messages (id,thread_id,user_id,role,body,provider,model,mode) values
  ('00000000-0000-7000-8000-0000000027b3','00000000-0000-7000-8000-0000000027a4','00000000-0000-7000-8000-0000000027b0','user','Bob question','openai','m','byok');
select set_config('app.user_id','00000000-0000-7000-8000-0000000027a0',true);
do $$ begin
  if (select count(*) from app.ai_threads) <> 3 then raise exception 'FAIL 27b: Alice sees % threads', (select count(*) from app.ai_threads); end if;
  if exists (select 1 from app.ai_threads where id = '00000000-0000-7000-8000-0000000027a4') then raise exception 'FAIL 27b2: Alice sees Bob''s thread'; end if;
  if exists (select 1 from app.ai_messages where thread_id = '00000000-0000-7000-8000-0000000027a4') then raise exception 'FAIL 27b3: Alice sees Bob''s message'; end if;
  begin
    insert into app.ai_threads (id,user_id,title) values ('00000000-0000-7000-8000-0000000027a9','00000000-0000-7000-8000-0000000027b0','As Bob');
    raise exception 'FAIL 27b4: Alice wrote Bob''s thread';
  exception when insufficient_privilege then null; end;
end $$;
-- 27c. Gina, client one's guest, may name only client one; Carl, client two's guest, never sees her.
select set_config('app.user_id','00000000-0000-7000-8000-0000000027c0',true);
insert into app.ai_threads (id,user_id,title,workspace_id,client_id) values
  ('00000000-0000-7000-8000-0000000027a5','00000000-0000-7000-8000-0000000027c0','Gina client one','00000000-0000-7000-8000-0000000027e1','00000000-0000-7000-8000-0000000027c1');
do $$ begin
  begin
    insert into app.ai_threads (id,user_id,title,workspace_id,client_id) values
      ('00000000-0000-7000-8000-0000000027a6','00000000-0000-7000-8000-0000000027c0','Gina client two','00000000-0000-7000-8000-0000000027e1','00000000-0000-7000-8000-0000000027c2');
    raise exception 'FAIL 27c: a guest wrote another client''s thread';
  exception when insufficient_privilege then null; end;
end $$;
select set_config('app.user_id','00000000-0000-7000-8000-0000000027d0',true);
do $$ begin
  if (select count(*) from app.ai_threads) <> 0 then raise exception 'FAIL 27c2: another client''s guest sees % threads', (select count(*) from app.ai_threads); end if;
end $$;
-- 27d. Leaving the workspace hides its threads, and a removed guest loses the thread; the rows stay.
reset role;
delete from app.memberships where user_id = '00000000-0000-7000-8000-0000000027a0'
  and workspace_id = '00000000-0000-7000-8000-0000000027e1';
delete from app.memberships where user_id = '00000000-0000-7000-8000-0000000027c0'
  and workspace_id = '00000000-0000-7000-8000-0000000027e1';
set local role kestrel_web;
select set_config('app.user_id','00000000-0000-7000-8000-0000000027a0',true);
do $$ begin
  if (select array_agg(id) from app.ai_threads) is distinct from array['00000000-0000-7000-8000-0000000027a1'::uuid]
    then raise exception 'FAIL 27d: a former member sees %', (select array_agg(id) from app.ai_threads); end if;
end $$;
select set_config('app.user_id','00000000-0000-7000-8000-0000000027c0',true);
do $$ begin
  if (select count(*) from app.ai_threads) <> 0 then raise exception 'FAIL 27d2: a removed guest sees % threads', (select count(*) from app.ai_threads); end if;
end $$;
-- 27e. Delete cascades to messages; Delete all removes every one of Bob's rows.
select set_config('app.user_id','00000000-0000-7000-8000-0000000027a0',true);
delete from app.ai_threads where id = '00000000-0000-7000-8000-0000000027a1';
select set_config('app.user_id','00000000-0000-7000-8000-0000000027b0',true);
delete from app.ai_threads where user_id = '00000000-0000-7000-8000-0000000027b0';
reset role;
do $$ begin
  if exists (select 1 from app.ai_messages where id = '00000000-0000-7000-8000-0000000027b1') then raise exception 'FAIL 27e: a deleted thread kept its message'; end if;
  if exists (select 1 from app.ai_threads where user_id = '00000000-0000-7000-8000-0000000027b0') then raise exception 'FAIL 27e2: Delete all left a thread'; end if;
  if exists (select 1 from app.ai_messages where user_id = '00000000-0000-7000-8000-0000000027b0') then raise exception 'FAIL 27e3: Delete all left a message'; end if;
end $$;
-- 27f. The shape checks: title, body, role, provider, mode, and a client without a workspace.
set local role kestrel_web;
select set_config('app.user_id','00000000-0000-7000-8000-0000000027a0',true);
insert into app.ai_threads (id,user_id,title) values
  ('00000000-0000-7000-8000-0000000027a7','00000000-0000-7000-8000-0000000027a0','Shape checks');
do $$ begin
  begin
    insert into app.ai_threads (user_id,title) values ('00000000-0000-7000-8000-0000000027a0','');
    raise exception 'FAIL 27f: an empty title';
  exception when check_violation then null; end;
  begin
    insert into app.ai_threads (user_id,title,client_id) values ('00000000-0000-7000-8000-0000000027a0','No workspace','00000000-0000-7000-8000-0000000027c1');
    raise exception 'FAIL 27f2: a client without a workspace';
  exception when check_violation then null; end;
  begin
    insert into app.ai_messages (thread_id,user_id,role,body,provider,model,mode) values
      ('00000000-0000-7000-8000-0000000027a7','00000000-0000-7000-8000-0000000027a0','system','x','anthropic','m','byok');
    raise exception 'FAIL 27f3: an unknown role';
  exception when check_violation then null; end;
  begin
    insert into app.ai_messages (thread_id,user_id,role,body,provider,model,mode) values
      ('00000000-0000-7000-8000-0000000027a7','00000000-0000-7000-8000-0000000027a0','user',repeat('x', 65537),'anthropic','m','byok');
    raise exception 'FAIL 27f4: a body over 64 KB';
  exception when check_violation then null; end;
  begin
    insert into app.ai_messages (thread_id,user_id,role,body,provider,model,mode) values
      ('00000000-0000-7000-8000-0000000027a7','00000000-0000-7000-8000-0000000027a0','user','x','not_a_provider','m','byok');
    raise exception 'FAIL 27f5: an unknown provider';
  exception when check_violation then null; end;
  begin
    insert into app.ai_messages (thread_id,user_id,role,body,provider,model,mode) values
      ('00000000-0000-7000-8000-0000000027a7','00000000-0000-7000-8000-0000000027a0','user','x','anthropic','m','not_a_mode');
    raise exception 'FAIL 27f6: an unknown mode';
  exception when check_violation then null; end;
end $$;
-- 28. K-741: the thread paging index descends on id too, so threadPage's forward scan and the
-- oldest-thread prune's backward scan both avoid a Sort. The old (user_id, updated_at desc, id)
-- index is gone.
do $$ begin
  if not exists (
    select 1 from pg_indexes
     where schemaname = 'app' and tablename = 'ai_threads'
       and indexname = 'ai_threads_user_updated_id'
       and indexdef = 'CREATE INDEX ai_threads_user_updated_id ON app.ai_threads USING btree (user_id, updated_at DESC, id DESC)'
  ) then raise exception 'FAIL 28: the thread paging index is missing or not (user_id, updated_at desc, id desc)'; end if;
  if exists (
    select 1 from pg_indexes
     where schemaname = 'app' and tablename = 'ai_threads'
       and indexname = 'ai_threads_user_updated'
  ) then raise exception 'FAIL 28b: the old thread paging index is still there'; end if;
end $$;
rollback;

-- 29. K-791: statuteActivityAsOf can read the newest timestamp at the index endpoint.
begin;
insert into core.jurisdictions values ('ocd-jurisdiction/country:us/state:wa/government','state','Washington','wa','53','America/Los_Angeles','Washington State Legislature',null) on conflict do nothing;
insert into core.sessions (id,jurisdiction_id,identifier,name,kind,bill_numbering) values
  ('00000000-0000-7000-8000-000000000001','ocd-jurisdiction/country:us/state:wa/government','2025-2026','2025-26','biennium',true) on conflict do nothing;
insert into core.statute_activity (jurisdiction_id, cite, session_id, bills, sections, computed_at)
select 'ocd-jurisdiction/country:us/state:wa/government', 'test-' || n,
       '00000000-0000-7000-8000-000000000001', 1, 1, now() - n * interval '1 second'
from generate_series(1, 1000) as n;
analyze core.statute_activity;
do $$ declare line text; has_limit boolean := false; begin
  for line in execute $query$
    explain select max(computed_at) from core.statute_activity
    where jurisdiction_id = 'ocd-jurisdiction/country:us/state:wa/government'
      and session_id = '00000000-0000-7000-8000-000000000001'
  $query$ loop
    if line like '%Limit%' then has_limit := true; end if;
    if has_limit and line like '%Index Only Scan using statute_activity_asof %' then return; end if;
  end loop;
  raise exception 'FAIL 29: max(computed_at) did not use an index-only scan on statute_activity_asof';
end $$;
rollback;

-- 30. K-798: a thread has a false-by-default pin, a pin update leaves updated_at alone, and the
-- pinned-first paging index and the two trigram search indexes exist.
begin;
insert into app.users (id,auth_user_id,email) values
  ('00000000-0000-7000-8000-0000000030a0','u_30a','alice30@firm.test');
set local role kestrel_web;
select set_config('app.user_id','00000000-0000-7000-8000-0000000030a0',true);
insert into app.ai_threads (id,user_id,title,updated_at) values
  ('00000000-0000-7000-8000-0000000030a1','00000000-0000-7000-8000-0000000030a0','Pin me','2026-12-01T00:00:00Z');
do $$ begin
  if (select pinned from app.ai_threads where id = '00000000-0000-7000-8000-0000000030a1') is distinct from false
    then raise exception 'FAIL 30: a new thread is not unpinned'; end if;
  update app.ai_threads set pinned = true where id = '00000000-0000-7000-8000-0000000030a1';
  if (select pinned from app.ai_threads where id = '00000000-0000-7000-8000-0000000030a1') is distinct from true
    then raise exception 'FAIL 30b: the pin did not stick'; end if;
  if (select updated_at from app.ai_threads where id = '00000000-0000-7000-8000-0000000030a1')
       is distinct from '2026-12-01T00:00:00Z'::timestamptz
    then raise exception 'FAIL 30c: pinning moved updated_at'; end if;
  if not exists (
    select 1 from pg_indexes
     where schemaname = 'app' and tablename = 'ai_threads'
       and indexname = 'ai_threads_user_pinned_updated_id'
       and indexdef = 'CREATE INDEX ai_threads_user_pinned_updated_id ON app.ai_threads USING btree (user_id, pinned DESC, updated_at DESC, id DESC)'
  ) then raise exception 'FAIL 30d: the pinned-first paging index is missing or wrong'; end if;
  if not exists (
    select 1 from pg_indexes
     where schemaname = 'app' and tablename = 'ai_threads'
       and indexname = 'ai_threads_title_trgm'
       and indexdef = 'CREATE INDEX ai_threads_title_trgm ON app.ai_threads USING gin (title gin_trgm_ops)'
  ) then raise exception 'FAIL 30e: the title trigram index is missing or wrong'; end if;
  if not exists (
    select 1 from pg_indexes
     where schemaname = 'app' and tablename = 'ai_messages'
       and indexname = 'ai_messages_body_trgm'
       and indexdef = 'CREATE INDEX ai_messages_body_trgm ON app.ai_messages USING gin (body gin_trgm_ops)'
  ) then raise exception 'FAIL 30f: the body trigram index is missing or wrong'; end if;
end $$;
rollback;

-- 31. K-940: saved views and calendar feeds under row-level security. A view's workspace and
-- maker are fixed, a view cannot point at another workspace's list, and the calendar feed owner
-- lookup works for a function owner that is neither a superuser nor BYPASSRLS (see owner_setup.sql),
-- restoring the caller's identity afterward.
begin;
insert into app.users (id,auth_user_id,email) values
  ('00000000-0000-7000-8000-00000000a11c','u_a','alice@firm.test'),
  ('00000000-0000-7000-8000-000000000b0b','u_b','bob@other.test');
insert into app.workspaces (id,slug,name,plan,created_by) values
  ('00000000-0000-7000-8000-0000000000e1','w1','Firm','firm','00000000-0000-7000-8000-00000000a11c'),
  ('00000000-0000-7000-8000-0000000000e2','w2','Other','team','00000000-0000-7000-8000-000000000b0b');
insert into app.memberships (user_id,workspace_id,role,client_id) values
  ('00000000-0000-7000-8000-00000000a11c','00000000-0000-7000-8000-0000000000e1','owner',null),
  ('00000000-0000-7000-8000-00000000a11c','00000000-0000-7000-8000-0000000000e2','editor',null),
  ('00000000-0000-7000-8000-000000000b0b','00000000-0000-7000-8000-0000000000e2','owner',null);
insert into app.watchlists (id,workspace_id,client_id,name,created_by) values
  ('00000000-0000-7000-8000-000000000d01','00000000-0000-7000-8000-0000000000e1',null,'Firm list','00000000-0000-7000-8000-00000000a11c'),
  ('00000000-0000-7000-8000-000000000d02','00000000-0000-7000-8000-0000000000e2',null,'Other list','00000000-0000-7000-8000-000000000b0b');
set local role kestrel_web;
select set_config('app.user_id','00000000-0000-7000-8000-00000000a11c',true);
insert into app.saved_views (workspace_id,created_by,name,scope,query) values
  ('00000000-0000-7000-8000-0000000000e1','00000000-0000-7000-8000-00000000a11c','Mine','bills','q=x');
insert into app.calendar_feeds (workspace_id,user_id,token_hash) values
  ('00000000-0000-7000-8000-0000000000e1','00000000-0000-7000-8000-00000000a11c',repeat('a',64));
do $$ begin
  update app.saved_views set name = 'Renamed' where workspace_id = '00000000-0000-7000-8000-0000000000e1' and name = 'Mine';
  if not found then raise exception 'FAIL 31a: could not rename a saved view'; end if;
  begin
    update app.saved_views set workspace_id = '00000000-0000-7000-8000-0000000000e2' where name = 'Renamed';
    raise exception 'FAIL 31b: the web role moved a saved view to another workspace';
  exception when insufficient_privilege then null; end;
  begin
    update app.saved_views set created_by = '00000000-0000-7000-8000-000000000b0b' where name = 'Renamed';
    raise exception 'FAIL 31c: the web role changed a saved view''s maker';
  exception when insufficient_privilege then null; end;
  begin
    insert into app.saved_views (workspace_id,created_by,name,scope,list_id,query) values
      ('00000000-0000-7000-8000-0000000000e1','00000000-0000-7000-8000-00000000a11c','Cross','list','00000000-0000-7000-8000-000000000d02','q=x');
    raise exception 'FAIL 31d: a saved view pointed at another workspace''s list';
  exception when insufficient_privilege then null; end;
  begin
    insert into app.calendar_feeds (workspace_id,user_id,token_hash) values
      ('00000000-0000-7000-8000-0000000000e1','00000000-0000-7000-8000-00000000a11c',repeat('b',64));
    raise exception 'FAIL 31e: a member got two live calendar feeds';
  exception when unique_violation then null; end;
end $$;
select set_config('app.user_id','',true);
do $$ begin
  if (select count(*) from app.calendar_feed_owner(repeat('a',64))) <> 1
    then raise exception 'FAIL 31f: the live feed owner lookup returned % rows', (select count(*) from app.calendar_feed_owner(repeat('a',64))); end if;
  if (select slug from app.calendar_feed_owner(repeat('a',64))) <> 'w1'
    then raise exception 'FAIL 31g: the live feed owner lookup returned the wrong slug'; end if;
  if coalesce(current_setting('app.user_id', true), '') <> ''
    then raise exception 'FAIL 31h: the feed owner lookup left app.user_id set to %', current_setting('app.user_id', true); end if;
end $$;
select set_config('app.user_id','00000000-0000-7000-8000-00000000a11c',true);
update app.calendar_feeds set revoked_at = now() where token_hash = repeat('a',64);
select set_config('app.user_id','',true);
do $$ begin
  if exists (select 1 from app.calendar_feed_owner(repeat('a',64)))
    then raise exception 'FAIL 31i: a revoked feed still has an owner'; end if;
  if coalesce(current_setting('app.user_id', true), '') <> ''
    then raise exception 'FAIL 31j: the feed owner lookup left app.user_id set after a miss'; end if;
end $$;

-- 32. Share metrics (K-1238): web increments only through record_share_metric(), never reads directly
do $$ begin
  perform app.record_share_metric('bill', 'wa/2025-2026/hb-1000', 'x', 'share');
  perform app.record_share_metric('bill', 'wa/2025-2026/hb-1000', 'x', 'share');
  perform app.record_share_metric('bill', 'wa/2025-2026/hb-1000', 'x', 'visit');
  begin
    perform count(*) from app.share_metrics;
    raise exception 'FAIL 32a: kestrel_web read app.share_metrics directly';
  exception when insufficient_privilege then null; end;
  begin
    insert into app.share_metrics (day, content_type, content_id, channel, event_kind)
    values (current_date, 'bill', 'x', 'x', 'share');
    raise exception 'FAIL 32b: kestrel_web inserted into app.share_metrics directly';
  exception when insufficient_privilege then null; end;
end $$;
reset role;
do $$ declare n_share int; n_visit int; begin
  select count into n_share from app.share_metrics
   where content_type = 'bill' and content_id = 'wa/2025-2026/hb-1000' and channel = 'x' and event_kind = 'share';
  select count into n_visit from app.share_metrics
   where content_type = 'bill' and content_id = 'wa/2025-2026/hb-1000' and channel = 'x' and event_kind = 'visit';
  if n_share <> 2 or n_visit <> 1 then
    raise exception 'FAIL 32c: share metrics counts (share=%, visit=%)', n_share, n_visit;
  end if;
end $$;
rollback;
