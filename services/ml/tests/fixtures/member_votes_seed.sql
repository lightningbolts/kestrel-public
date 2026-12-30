-- Test data for the K-192 voting-record counts (services/ml/tests/test_member_votes.py), loaded
-- after members_seed.sql as the local superuser, standing in for the normalizer. Synthetic names.
--
-- Washington roll calls. Ana is a Democrat with Cal (2023-24) and Dee, Ben a Republican.
--   w1 (2025): Ana nay, Dee aye, Ian nay -> Ana and Dee tie, so the Democrats have no majority.
--   w2 (2025): Ana nay, Dee aye, a third Democrat (unlinked) aye -> Ana breaks.
--   w3 (2025): Ana paired_aye, Dee aye -> paired counts as aye, and never as a break.
--   w4 (2025): Ana excused, Dee aye -> not voting.
--   w5 (2025): a committee report Ana signed -> not a roll call, left out.
--   w6 (2025): Ana aye, Dee aye, removed -> left out.
--   w7 (2023): Ana aye, Cal nay, Ben nay, Ana's party splits 1-1; Ben alone, with his party.
insert into core.people (id, full_name, sort_name) values
  ('00000000-0000-7000-8000-000000000104', 'Dee Park', 'Park, Dee'),
  ('00000000-0000-7000-8000-000000000105', 'Ian Fox', 'Fox, Ian');
insert into core.votes (id, session_id, chamber_id, voted_on, motion, motion_kind, threshold, record_kind,
                        result, source_key, removed_at)
values
  ('00000000-0000-7000-8000-00000000f001', '00000000-0000-7000-8000-000000000a25', 'wa-lower', '2025-02-01', 'Final passage', 'passage', 'majority_voting', 'roll_call', 'pass', 'test/k192/1', null),
  ('00000000-0000-7000-8000-00000000f002', '00000000-0000-7000-8000-000000000a25', 'wa-lower', '2025-02-02', 'Amendment 4', 'amendment', 'majority_voting', 'roll_call', 'pass', 'test/k192/2', null),
  ('00000000-0000-7000-8000-00000000f003', '00000000-0000-7000-8000-000000000a25', 'wa-lower', '2025-02-03', 'Final passage', 'passage', 'majority_voting', 'roll_call', 'pass', 'test/k192/3', null),
  ('00000000-0000-7000-8000-00000000f004', '00000000-0000-7000-8000-000000000a25', 'wa-lower', '2025-02-04', 'Final passage', 'passage', 'majority_voting', 'roll_call', 'pass', 'test/k192/4', null),
  ('00000000-0000-7000-8000-00000000f005', '00000000-0000-7000-8000-000000000a25', 'wa-lower', '2025-02-05', 'Do pass', 'committee', 'majority_committee', 'committee_report', 'pass', 'test/k192/5', null),
  ('00000000-0000-7000-8000-00000000f006', '00000000-0000-7000-8000-000000000a25', 'wa-lower', '2025-02-06', 'Final passage', 'passage', 'majority_voting', 'roll_call', 'pass', 'test/k192/6', now()),
  ('00000000-0000-7000-8000-00000000f007', '00000000-0000-7000-8000-000000000a23', 'wa-lower', '2023-03-01', 'Final passage', 'passage', 'majority_voting', 'roll_call', 'pass', 'test/k192/7', null);
insert into core.vote_casts (vote_id, person_id, name_raw, position, party_at_vote) values
  ('00000000-0000-7000-8000-00000000f001', '00000000-0000-7000-8000-000000000101', 'Moreno', 'nay', 'Democratic'),
  ('00000000-0000-7000-8000-00000000f001', '00000000-0000-7000-8000-000000000104', 'Park', 'aye', 'Democratic'),
  ('00000000-0000-7000-8000-00000000f001', '00000000-0000-7000-8000-000000000105', 'Fox', 'nay', 'Independent'),
  ('00000000-0000-7000-8000-00000000f002', '00000000-0000-7000-8000-000000000101', 'Moreno', 'nay', 'Democratic'),
  ('00000000-0000-7000-8000-00000000f002', '00000000-0000-7000-8000-000000000104', 'Park', 'aye', 'Democratic'),
  ('00000000-0000-7000-8000-00000000f002', null, 'Unlinked', 'aye', 'Democratic'),
  ('00000000-0000-7000-8000-00000000f003', '00000000-0000-7000-8000-000000000101', 'Moreno', 'paired_aye', 'Democratic'),
  ('00000000-0000-7000-8000-00000000f003', '00000000-0000-7000-8000-000000000104', 'Park', 'aye', 'Democratic'),
  ('00000000-0000-7000-8000-00000000f004', '00000000-0000-7000-8000-000000000101', 'Moreno', 'excused', 'Democratic'),
  ('00000000-0000-7000-8000-00000000f004', '00000000-0000-7000-8000-000000000104', 'Park', 'aye', 'Democratic'),
  ('00000000-0000-7000-8000-00000000f005', '00000000-0000-7000-8000-000000000101', 'Moreno', 'do_pass', 'Democratic'),
  ('00000000-0000-7000-8000-00000000f006', '00000000-0000-7000-8000-000000000101', 'Moreno', 'aye', 'Democratic'),
  ('00000000-0000-7000-8000-00000000f006', '00000000-0000-7000-8000-000000000104', 'Park', 'nay', 'Democratic'),
  ('00000000-0000-7000-8000-00000000f007', '00000000-0000-7000-8000-000000000101', 'Moreno', 'aye', 'Democratic'),
  ('00000000-0000-7000-8000-00000000f007', '00000000-0000-7000-8000-000000000103', 'Reyes', 'nay', 'Democratic'),
  ('00000000-0000-7000-8000-00000000f007', '00000000-0000-7000-8000-000000000102', 'Ortiz', 'nay', 'Republican');
