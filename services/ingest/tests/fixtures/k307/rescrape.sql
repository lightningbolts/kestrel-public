-- K-307 (decision 0380): what `scheduled-run.sh mi --session 2023-2024` leaves in os after the
-- fixed scraper (decision 0376) rescrapes the past session. The import gives each re-scraped
-- roll call a new id and moves updated_at on every row it touched.
-- * Roll call 640: corrected names, and the chamber's printed totals (4 to 1) instead of the
--   number of rows (2 to 1): other counts, so a new vote.
-- * Roll call 641: corrected names, the same counts (3 to 1): the same roll call, re-keyed.
-- * SB 1 gains its enrolled version; SB 2 is a bill the earlier scrape did not have.
delete from os.opencivicdata_personvote where vote_event_id in
  ('ocd-vote/d1000000-0000-4000-8000-0000000000a1', 'ocd-vote/d1000000-0000-4000-8000-0000000000b1');
delete from os.opencivicdata_votecount where vote_event_id in
  ('ocd-vote/d1000000-0000-4000-8000-0000000000a1', 'ocd-vote/d1000000-0000-4000-8000-0000000000b1');
delete from os.opencivicdata_voteevent where id in
  ('ocd-vote/d1000000-0000-4000-8000-0000000000a1', 'ocd-vote/d1000000-0000-4000-8000-0000000000b1');

insert into os.opencivicdata_voteevent (created_at, updated_at, extras, id, identifier,
  motion_text, motion_classification, start_date, result, bill_id, bill_action_id,
  legislative_session_id, organization_id, "order", dedupe_key) values
  (now(), now(), '{}', 'ocd-vote/d2000000-0000-4000-8000-0000000000a2', '640', 'Passed',
   '{passage}', '2024-12-03', 'pass', 'ocd-bill/7d3c1a10-2b4e-4f5a-9c6d-2023000000a1', null,
   '6b0bd3e2-6f1c-5c0e-9a51-6e1e8a9b2023',
   'ocd-organization/3c7c04d6-5d2e-5f30-8b8c-9d0e1f2a3b42', 0, null),
  (now(), now(), '{}', 'ocd-vote/d2000000-0000-4000-8000-0000000000b2', '641',
   'Amendment adopted', '{amendment-passage}', '2024-12-04', 'pass',
   'ocd-bill/7d3c1a10-2b4e-4f5a-9c6d-2023000000a1', null,
   '6b0bd3e2-6f1c-5c0e-9a51-6e1e8a9b2023',
   'ocd-organization/3c7c04d6-5d2e-5f30-8b8c-9d0e1f2a3b42', 1, null);

insert into os.opencivicdata_votecount (id, option, value, vote_event_id) values
  ('e2000000-0000-4000-8000-000000000001', 'yes', 4, 'ocd-vote/d2000000-0000-4000-8000-0000000000a2'),
  ('e2000000-0000-4000-8000-000000000002', 'no', 1, 'ocd-vote/d2000000-0000-4000-8000-0000000000a2'),
  ('e2000000-0000-4000-8000-000000000003', 'yes', 3, 'ocd-vote/d2000000-0000-4000-8000-0000000000b2'),
  ('e2000000-0000-4000-8000-000000000004', 'no', 1, 'ocd-vote/d2000000-0000-4000-8000-0000000000b2');

insert into os.opencivicdata_personvote (id, option, voter_name, note, vote_event_id, voter_id)
  values
  ('f2000000-0000-4000-8000-000000000001', 'yes', 'Geiss', '',
   'ocd-vote/d2000000-0000-4000-8000-0000000000a2', null),
  ('f2000000-0000-4000-8000-000000000002', 'yes', 'McMorrow', '',
   'ocd-vote/d2000000-0000-4000-8000-0000000000a2', null),
  ('f2000000-0000-4000-8000-000000000003', 'yes', 'Moss', '',
   'ocd-vote/d2000000-0000-4000-8000-0000000000a2', null),
  ('f2000000-0000-4000-8000-000000000004', 'yes', 'Albert', '',
   'ocd-vote/d2000000-0000-4000-8000-0000000000a2', null),
  ('f2000000-0000-4000-8000-000000000005', 'no', 'Bellino', '',
   'ocd-vote/d2000000-0000-4000-8000-0000000000a2', null),
  ('f2000000-0000-4000-8000-000000000006', 'yes', 'Bumstead', '',
   'ocd-vote/d2000000-0000-4000-8000-0000000000b2', null),
  ('f2000000-0000-4000-8000-000000000007', 'yes', 'Daley', '',
   'ocd-vote/d2000000-0000-4000-8000-0000000000b2', null),
  ('f2000000-0000-4000-8000-000000000008', 'yes', 'Albert', '',
   'ocd-vote/d2000000-0000-4000-8000-0000000000b2', null),
  ('f2000000-0000-4000-8000-000000000009', 'no', 'Bellino', '',
   'ocd-vote/d2000000-0000-4000-8000-0000000000b2', null);

insert into os.opencivicdata_billversion (id, note, date, extras, bill_id, classification)
  values ('b2000000-0000-4000-8000-000000000001', 'Enrolled', '2024-12-18', '{}',
   'ocd-bill/7d3c1a10-2b4e-4f5a-9c6d-2023000000a1', '');
insert into os.opencivicdata_billversionlink (id, media_type, url, version_id) values
  ('c2000000-0000-4000-8000-000000000001', 'application/pdf',
   'https://www.legislature.mi.gov/documents/2023-2024/billenrolled/Senate/pdf/2023-SNB-0001.pdf',
   'b2000000-0000-4000-8000-000000000001');

insert into os.opencivicdata_bill (created_at, updated_at, extras, id, identifier, title,
  classification, subject, from_organization_id, legislative_session_id, first_action_date,
  latest_action_date, latest_action_description, latest_passage_date, citations) values
  (now(), now(), '{}', 'ocd-bill/7d3c1a10-2b4e-4f5a-9c6d-2023000000a2', 'SB 2',
   'Education: school safety; drills; revise.', '{bill}', '{}',
   'ocd-organization/3c7c04d6-5d2e-5f30-8b8c-9d0e1f2a3b42',
   '6b0bd3e2-6f1c-5c0e-9a51-6e1e8a9b2023', '2023-01-12', '2023-01-12',
   'Referred to Committee on Education', '', '[]');
insert into os.opencivicdata_billaction (id, description, date, classification, "order",
  bill_id, organization_id) values
  ('a2000000-0000-4000-8000-000000000001', 'Introduced by Senator Daley', '2023-01-12',
   '{introduction}', 0, 'ocd-bill/7d3c1a10-2b4e-4f5a-9c6d-2023000000a2',
   'ocd-organization/3c7c04d6-5d2e-5f30-8b8c-9d0e1f2a3b42'),
  ('a2000000-0000-4000-8000-000000000002', 'Referred to Committee on Education', '2023-01-12',
   '{referral-committee}', 1, 'ocd-bill/7d3c1a10-2b4e-4f5a-9c6d-2023000000a2',
   'ocd-organization/3c7c04d6-5d2e-5f30-8b8c-9d0e1f2a3b42');

update os.opencivicdata_bill set updated_at = now()
  where legislative_session_id = '6b0bd3e2-6f1c-5c0e-9a51-6e1e8a9b2023';
