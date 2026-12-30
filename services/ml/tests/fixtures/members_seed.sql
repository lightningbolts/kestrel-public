-- Test data for the K-50 member activity job (services/ml/tests/test_members.py). Loaded as the
-- local superuser into an empty scratch database, standing in for the normalizer, the only writer
-- of core (AGENTS.md rule 2). Synthetic names; tests only (rule 10).
--
-- What the tests expect from it:
--   Ana (Washington House, sitting): prime sponsor of HB 1001 and HB 1002 of 2025-26 and HB 1001
--   of 2023-24, cosponsor of HB 1003 (added 2025-02-10, her newest sponsorship); HB 1004
--   (sponsorship withdrawn) and HB 1005 (bill removed) do not count.
--   Ben (Washington House, left in 2025): listed by that seat; prime sponsor of HB 1100 of 2023-24.
--   Cal (Washington House, then the U.S. House): listed by his U.S. House seat; cosponsor of HB 1001.
--   A roll call on 2025-03-05 counts; a later voice vote and a removed roll call do not.

insert into core.jurisdictions (id, kind, name, abbr, fips, timezone, legislature_name) values
  ('ocd-jurisdiction/country:us/state:wa/government', 'state', 'Washington', 'wa', '53', 'America/Los_Angeles', 'Washington State Legislature'),
  ('ocd-jurisdiction/country:us/government', 'federal', 'United States', 'us', null, 'America/New_York', 'Congress');

insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats) values
  ('wa-lower', 'ocd-jurisdiction/country:us/state:wa/government', 'lower', 'House of Representatives', 'Representative', 98),
  ('us-lower', 'ocd-jurisdiction/country:us/government', 'lower', 'House of Representatives', 'Representative', 435);

insert into core.sessions (id, jurisdiction_id, identifier, name, kind, bill_numbering, start_date, end_date) values
  ('00000000-0000-7000-8000-000000000a25', 'ocd-jurisdiction/country:us/state:wa/government', '2025-2026', '2025-26 session', 'biennium', true, '2025-01-13', null),
  ('00000000-0000-7000-8000-000000000a23', 'ocd-jurisdiction/country:us/state:wa/government', '2023-2024', '2023-24 session', 'biennium', true, '2023-01-09', '2024-12-31'),
  ('00000000-0000-7000-8000-000000000119', 'ocd-jurisdiction/country:us/government', '119', '119th Congress', 'congress', true, '2025-01-03', '2027-01-03');

insert into core.people (id, full_name, sort_name) values
  ('00000000-0000-7000-8000-000000000101', 'Ana Moreno', 'Moreno, Ana'),
  ('00000000-0000-7000-8000-000000000102', 'Ben Ortiz', 'Ortiz, Ben'),
  ('00000000-0000-7000-8000-000000000103', 'Cal Reyes', 'Reyes, Cal');

insert into core.person_roles (person_id, chamber_id, party, start_date, end_date, end_reason) values
  ('00000000-0000-7000-8000-000000000101', 'wa-lower', 'Democratic', '2019-01-14', null, null),
  ('00000000-0000-7000-8000-000000000102', 'wa-lower', 'Republican', '2017-01-09', '2025-01-13', 'term_end'),
  ('00000000-0000-7000-8000-000000000103', 'wa-lower', 'Democratic', '2021-01-11', '2025-01-03', 'resigned'),
  ('00000000-0000-7000-8000-000000000103', 'us-lower', 'Democratic', '2025-01-03', null, null);

insert into core.bills (id, jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title,
                        stage, introduced_on, content_hash, changed_at, removed_at)
values
  ('00000000-0000-7000-8000-00000000b001', 'ocd-jurisdiction/country:us/state:wa/government', '00000000-0000-7000-8000-000000000a25', 'wa-lower', 'HB', 1001, 'HB 1001', 'Test bill 1', 'introduced', '2025-01-13', '\x00', now(), null),
  ('00000000-0000-7000-8000-00000000b002', 'ocd-jurisdiction/country:us/state:wa/government', '00000000-0000-7000-8000-000000000a25', 'wa-lower', 'HB', 1002, 'HB 1002', 'Test bill 2', 'introduced', '2025-01-20', '\x00', now(), null),
  ('00000000-0000-7000-8000-00000000b003', 'ocd-jurisdiction/country:us/state:wa/government', '00000000-0000-7000-8000-000000000a25', 'wa-lower', 'HB', 1003, 'HB 1003', 'Test bill 3', 'introduced', '2025-01-27', '\x00', now(), null),
  ('00000000-0000-7000-8000-00000000b004', 'ocd-jurisdiction/country:us/state:wa/government', '00000000-0000-7000-8000-000000000a25', 'wa-lower', 'HB', 1004, 'HB 1004', 'Test bill 4', 'introduced', '2025-06-01', '\x00', now(), null),
  ('00000000-0000-7000-8000-00000000b005', 'ocd-jurisdiction/country:us/state:wa/government', '00000000-0000-7000-8000-000000000a25', 'wa-lower', 'HB', 1005, 'HB 1005', 'Test bill 5', 'introduced', '2025-06-02', '\x00', now(), now()),
  ('00000000-0000-7000-8000-00000000b023', 'ocd-jurisdiction/country:us/state:wa/government', '00000000-0000-7000-8000-000000000a23', 'wa-lower', 'HB', 1001, 'HB 1001', 'Old test bill', 'introduced', '2023-01-09', '\x00', now(), null),
  ('00000000-0000-7000-8000-00000000b024', 'ocd-jurisdiction/country:us/state:wa/government', '00000000-0000-7000-8000-000000000a23', 'wa-lower', 'HB', 1100, 'HB 1100', 'Old test bill 2', 'introduced', '2024-01-08', '\x00', now(), null),
  ('00000000-0000-7000-8000-00000000b119', 'ocd-jurisdiction/country:us/government', '00000000-0000-7000-8000-000000000119', 'us-lower', 'HR', 1, 'H.R. 1', 'A federal test bill', 'introduced', '2025-01-09', '\x00', now(), null);

insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal, added_on, removed_on) values
  ('00000000-0000-7000-8000-00000000b001', '00000000-0000-7000-8000-000000000101', 'Moreno', 'primary', 1, null, null),
  ('00000000-0000-7000-8000-00000000b002', '00000000-0000-7000-8000-000000000101', 'Moreno', 'primary', 1, null, null),
  ('00000000-0000-7000-8000-00000000b003', '00000000-0000-7000-8000-000000000101', 'Moreno', 'cosponsor', 2, '2025-02-10', null),
  ('00000000-0000-7000-8000-00000000b004', '00000000-0000-7000-8000-000000000101', 'Moreno', 'primary', 1, null, '2025-06-10'),
  ('00000000-0000-7000-8000-00000000b005', '00000000-0000-7000-8000-000000000101', 'Moreno', 'primary', 1, null, null),
  ('00000000-0000-7000-8000-00000000b023', '00000000-0000-7000-8000-000000000101', 'Moreno', 'primary', 1, null, null),
  ('00000000-0000-7000-8000-00000000b024', '00000000-0000-7000-8000-000000000102', 'Ortiz', 'primary', 1, null, null),
  ('00000000-0000-7000-8000-00000000b001', '00000000-0000-7000-8000-000000000103', 'Reyes', 'cosponsor', 2, '2024-12-01', null),
  ('00000000-0000-7000-8000-00000000b119', null, 'Someone Else', 'primary', 1, null, null);

insert into core.votes (id, session_id, chamber_id, bill_id, voted_on, motion, motion_kind, threshold, record_kind, result, source_key, removed_at)
values
  ('00000000-0000-7000-8000-00000000e001', '00000000-0000-7000-8000-000000000119', 'us-lower', '00000000-0000-7000-8000-00000000b119', '2025-03-05', 'On passage', 'passage', 'majority_voting', 'roll_call', 'pass', 'test/k50/1', null),
  ('00000000-0000-7000-8000-00000000e002', '00000000-0000-7000-8000-000000000119', 'us-lower', '00000000-0000-7000-8000-00000000b119', '2025-04-01', 'On the motion', 'procedural', 'majority_voting', 'voice', 'pass', 'test/k50/2', null),
  ('00000000-0000-7000-8000-00000000e003', '00000000-0000-7000-8000-000000000119', 'us-lower', '00000000-0000-7000-8000-00000000b119', '2025-05-01', 'On passage', 'passage', 'majority_voting', 'roll_call', 'pass', 'test/k50/3', now());

insert into core.vote_casts (vote_id, person_id, name_raw, position) values
  ('00000000-0000-7000-8000-00000000e001', '00000000-0000-7000-8000-000000000103', 'Reyes', 'aye'),
  ('00000000-0000-7000-8000-00000000e002', '00000000-0000-7000-8000-000000000103', 'Reyes', 'aye'),
  ('00000000-0000-7000-8000-00000000e003', '00000000-0000-7000-8000-000000000103', 'Reyes', 'nay');
