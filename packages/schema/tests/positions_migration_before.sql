-- K-88 migration check, part 1 (scripts/db/positions-migration-test.sh). Runs on a database at
-- Drizzle migration 0009, before app.positions exists: one item for each old position value,
-- one with a client, and one whose position was changed (an audit row names who and when). A
-- second list tracks two of the bills again: once with a different, newer value (the newer one
-- wins and the older goes into the notes) and once with the same value (nothing to note).
\set QUIET on
insert into core.jurisdictions values ('ocd-jurisdiction/country:us/state:wa/government','state','Washington','wa','53','America/Los_Angeles','Washington State Legislature',null);
insert into core.sessions (id,jurisdiction_id,identifier,name,kind,bill_numbering) values
  ('00000000-0000-7000-8000-000000000001','ocd-jurisdiction/country:us/state:wa/government','2025-2026','2025-26','biennium',true);
insert into core.bills (id,jurisdiction_id,session_id,bill_type,base_number,identifier,title,stage,content_hash,changed_at) values
  ('00000000-0000-7000-8000-0000000000b1','ocd-jurisdiction/country:us/state:wa/government','00000000-0000-7000-8000-000000000001','HB',1001,'HB 1001','A','introduced','\x00',now()),
  ('00000000-0000-7000-8000-0000000000b2','ocd-jurisdiction/country:us/state:wa/government','00000000-0000-7000-8000-000000000001','HB',1002,'HB 1002','B','introduced','\x00',now()),
  ('00000000-0000-7000-8000-0000000000b3','ocd-jurisdiction/country:us/state:wa/government','00000000-0000-7000-8000-000000000001','HB',1003,'HB 1003','C','introduced','\x00',now()),
  ('00000000-0000-7000-8000-0000000000b4','ocd-jurisdiction/country:us/state:wa/government','00000000-0000-7000-8000-000000000001','HB',1004,'HB 1004','D','introduced','\x00',now());
-- HB 1001 has two versions; the newer one is what a moved position applies to.
insert into core.bill_versions (id,bill_id,source_version_key,version_label,ordinal,url) values
  ('00000000-0000-7000-8000-0000000000f1','00000000-0000-7000-8000-0000000000b1','v1','Original',1,'https://example.test/1'),
  ('00000000-0000-7000-8000-0000000000f2','00000000-0000-7000-8000-0000000000b1','v2','SHB',2,'https://example.test/2');
insert into app.users (id,auth_user_id,email) values
  ('00000000-0000-7000-8000-00000000a11c','u_a','alice@firm.test'),
  ('00000000-0000-7000-8000-000000000b0b','u_b','bob@firm.test');
insert into app.workspaces (id,slug,name,plan,created_by) values
  ('00000000-0000-7000-8000-0000000000e1','w1','Firm','firm','00000000-0000-7000-8000-00000000a11c');
insert into app.clients (id,workspace_id,name) values
  ('00000000-0000-7000-8000-0000000000c1','00000000-0000-7000-8000-0000000000e1','Washington Nurses');
insert into app.watchlists (id,workspace_id,name,created_by) values
  ('00000000-0000-7000-8000-000000000d01','00000000-0000-7000-8000-0000000000e1','List','00000000-0000-7000-8000-00000000a11c'),
  ('00000000-0000-7000-8000-000000000d02','00000000-0000-7000-8000-0000000000e1','Budget','00000000-0000-7000-8000-00000000a11c');
insert into app.watchlist_items (id,workspace_id,watchlist_id,bill_id,position,client_id,added_by,added_at) values
  ('00000000-0000-7000-8000-0000000010a1','00000000-0000-7000-8000-0000000000e1','00000000-0000-7000-8000-000000000d01','00000000-0000-7000-8000-0000000000b1','support','00000000-0000-7000-8000-0000000000c1','00000000-0000-7000-8000-00000000a11c','2026-01-05 10:00+00'),
  ('00000000-0000-7000-8000-0000000010a2','00000000-0000-7000-8000-0000000000e1','00000000-0000-7000-8000-000000000d01','00000000-0000-7000-8000-0000000000b2','oppose',null,'00000000-0000-7000-8000-00000000a11c','2026-01-05 10:00+00'),
  ('00000000-0000-7000-8000-0000000010a3','00000000-0000-7000-8000-0000000000e1','00000000-0000-7000-8000-000000000d01','00000000-0000-7000-8000-0000000000b3','monitor',null,'00000000-0000-7000-8000-00000000a11c','2026-01-05 10:00+00'),
  ('00000000-0000-7000-8000-0000000010a4','00000000-0000-7000-8000-0000000000e1','00000000-0000-7000-8000-000000000d01','00000000-0000-7000-8000-0000000000b4','amend',null,'00000000-0000-7000-8000-00000000a11c','2026-01-05 10:00+00'),
  ('00000000-0000-7000-8000-0000000010b2','00000000-0000-7000-8000-0000000000e1','00000000-0000-7000-8000-000000000d02','00000000-0000-7000-8000-0000000000b2','support',null,'00000000-0000-7000-8000-000000000b0b','2026-03-01 10:00+00'),
  ('00000000-0000-7000-8000-0000000010b3','00000000-0000-7000-8000-0000000000e1','00000000-0000-7000-8000-000000000d02','00000000-0000-7000-8000-0000000000b3','monitor',null,'00000000-0000-7000-8000-000000000b0b','2026-03-01 10:00+00');
insert into app.audit_log (workspace_id,actor_id,action,target_type,target_id,before,after,at) values
  ('00000000-0000-7000-8000-0000000000e1','00000000-0000-7000-8000-000000000b0b','position.changed','watchlist_item','00000000-0000-7000-8000-0000000010a4','{"position":"monitor"}','{"position":"amend"}','2026-02-01 09:00+00');
