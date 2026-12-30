-- Test data for the K-51 legislature dashboards and national map, loaded after
-- dashboards_seed.sql (services/ml/tests/test_dashboards.py, apps/web/test/dashboards.test.tsx).
-- Synthetic names; tests only (AGENTS.md rule 10). Counted as of 2026-11-20.
--
-- What the tests expect from it:
--   Oregon, an Open States state with a session per year: 2026 regular session 25 bills
--   (HB 4001-4025), 5 enacted (20%); 2025 regular session 4 bills. Bills 1-3 were acted on
--   2026-11-18 (in the last 7 days), and bills 1-2 again on 2026-11-15; bills 4-6 on 2026-11-01.
--   So 3 bills acted on in the last 7 days, and 8 actions over 28 days, 2 a week, on 6 bills.
--   The openstates source is 10 days past its freshness target, so Oregon is "Not current".
--   House: one Democrat, one Republican.
--   Idaho: the legislature exists, with nothing loaded yet.

insert into core.jurisdictions (id, kind, name, abbr, fips, timezone, legislature_name) values
  ('ocd-jurisdiction/country:us/state:or/government', 'state', 'Oregon', 'or', '41', 'America/Los_Angeles', 'Oregon Legislative Assembly'),
  ('ocd-jurisdiction/country:us/state:id/government', 'state', 'Idaho', 'id', '16', 'America/Boise', 'Idaho Legislature');

insert into ingest.runs (id, adapter, jurisdiction_id, kind, status, started_at, finished_at, code_version)
overriding system value values
  (911, 'openstates', 'ocd-jurisdiction/country:us/state:or/government', 'live', 'succeeded',
   '2026-11-10 06:00Z', '2026-11-10 06:30Z', 'test');

insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats) values
  ('or-lower', 'ocd-jurisdiction/country:us/state:or/government', 'lower', 'House of Representatives', 'Representative', 2),
  ('or-upper', 'ocd-jurisdiction/country:us/state:or/government', 'upper', 'Senate', 'Senator', 1),
  ('id-lower', 'ocd-jurisdiction/country:us/state:id/government', 'lower', 'House of Representatives', 'Representative', 70),
  ('id-upper', 'ocd-jurisdiction/country:us/state:id/government', 'upper', 'Senate', 'Senator', 35);

insert into core.sessions (id, jurisdiction_id, identifier, name, kind, bill_numbering, start_date, end_date) values
  ('00000000-0000-7000-8000-00000000f026', 'ocd-jurisdiction/country:us/state:or/government', '2026R1', '2026 Regular Session', 'regular', true, '2026-02-02', '2026-03-08'),
  ('00000000-0000-7000-8000-00000000f025', 'ocd-jurisdiction/country:us/state:or/government', '2025R1', '2025 Regular Session', 'regular', true, '2025-01-13', '2025-06-27');

insert into ingest.adapter_health (adapter, jurisdiction_id, checked_at, target, in_session, last_success,
                                   last_started, lag, status)
values ('openstates', 'ocd-jurisdiction/country:us/state:or/government', '2026-11-20 12:00Z', interval '6 hours',
        true, '2026-11-10 06:30Z', '2026-11-10 06:00Z', interval '10 days', 'stale');

insert into core.people (id, full_name, sort_name, last_run_id) values
  ('00000000-0000-7000-8000-000000000f01', 'Ruth Fenn', 'Fenn, Ruth', 911),
  ('00000000-0000-7000-8000-000000000f02', 'Saul Gray', 'Gray, Saul', 911);
insert into core.person_roles (person_id, chamber_id, party, start_date) values
  ('00000000-0000-7000-8000-000000000f01', 'or-lower', 'Democratic', '2025-01-13'),
  ('00000000-0000-7000-8000-000000000f02', 'or-lower', 'Republican', '2025-01-13');

insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title,
                        stage, introduced_on, last_action_on, content_hash, changed_at, last_run_id)
select 'ocd-jurisdiction/country:us/state:or/government', '00000000-0000-7000-8000-00000000f026', 'or-lower', 'HB',
       4000 + n, 'HB ' || (4000 + n), 'Relating to test subject ' || n,
       case when n <= 5 then 'enacted' else 'in_committee' end,
       '2026-02-02'::date + n,
       case when n <= 3 then '2026-11-18'::date when n <= 6 then '2026-11-01'::date else '2026-02-20'::date end,
       '\x00', now(), 911
  from generate_series(1, 25) as n;
insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title,
                        stage, introduced_on, last_action_on, content_hash, changed_at, last_run_id)
select 'ocd-jurisdiction/country:us/state:or/government', '00000000-0000-7000-8000-00000000f025', 'or-lower', 'HB',
       2000 + n, 'HB ' || (2000 + n), 'Relating to earlier subject ' || n, 'dead',
       '2025-01-13'::date + n, '2025-03-01'::date, '\x00', now(), 911
  from generate_series(1, 4) as n;

-- Introduction actions in February (outside the 28 days), then the recent ones.
insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, description, action_hash, last_run_id)
select b.id, 1, b.introduced_on, 'or-lower', 'First reading.', sha256(convert_to(b.id::text || 'intro', 'UTF8')), 911
  from core.bills b where b.jurisdiction_id = 'ocd-jurisdiction/country:us/state:or/government';
insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, description, action_hash, last_run_id)
select b.id, k, d::date, 'or-lower', 'Interim action ' || k, sha256(convert_to(b.id::text || k, 'UTF8')), 911
  from core.bills b
  cross join lateral (values
    (2, case when b.base_number <= 4003 then '2026-11-18' when b.base_number <= 4006 then '2026-11-01' end),
    (3, case when b.base_number <= 4002 then '2026-11-15' end)) as x(k, d)
 where b.session_id = '00000000-0000-7000-8000-00000000f026' and x.d is not null;
-- The five enacted bills passed on 2026-03-01, inside the session, for session pace.
insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, description, classification, action_hash, last_run_id)
select b.id, 4, '2026-03-01', 'or-upper', 'Third reading, passed.', '{passage}',
       sha256(convert_to(b.id::text || 'passed', 'UTF8')), 911
  from core.bills b where b.session_id = '00000000-0000-7000-8000-00000000f026' and b.stage = 'enacted';
