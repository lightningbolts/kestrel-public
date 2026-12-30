-- K-307 (decision 0380): Michigan rows in os as openstates-core writes them (column formats of
-- the 2026-11 os schema, tests/fixtures/openstates/os_tables.sql). Ids and names are made up;
-- the shape of the run-together casts is the one decision 0376 measured in production.
-- 2023-2024 has ended; 2025-2026 is the current session. SB 1 of 2023-2024 holds two Senate
-- roll calls whose casts are rows of names run together, with counts that are the number of
-- rows ("Geiss McMorrow Moss" is one voter). HB 4001 of 2025-2026 is a current bill.
insert into os.opencivicdata_jurisdiction (created_at, updated_at, extras, id, name, url,
  classification, latest_bill_update, latest_people_update, division_id) values
  ('2026-11-01T00:00:00+00:00', '2026-11-01T00:00:00+00:00', '{}',
   'ocd-jurisdiction/country:us/state:mi/government', 'Michigan',
   'https://legislature.mi.gov', 'government', '2026-11-01T00:00:00+00:00',
   '2026-11-01T00:00:00+00:00', 'ocd-division/country:us/state:mi');

insert into os.opencivicdata_legislativesession (id, identifier, name, classification,
  start_date, end_date, jurisdiction_id, active) values
  ('6b0bd3e2-6f1c-5c0e-9a51-6e1e8a9b2023', '2023-2024', '2023-2024 Regular Session', 'primary',
   '2023-01-11', '2024-12-31', 'ocd-jurisdiction/country:us/state:mi/government', false),
  ('6b0bd3e2-6f1c-5c0e-9a51-6e1e8a9b2025', '2025-2026', '2025-2026 Regular Session', 'primary',
   '2025-01-08', '2026-12-31', 'ocd-jurisdiction/country:us/state:mi/government', true);

insert into os.opencivicdata_organization (created_at, updated_at, extras, id, name,
  classification, jurisdiction_id, parent_id, links, sources, other_names) values
  ('2026-11-01T00:00:00+00:00', '2026-11-01T00:00:00+00:00', '{}',
   'ocd-organization/1a5ae2b4-3b0c-5d1e-8f6a-7b8c9d0e1f20', 'Legislature', 'legislature',
   'ocd-jurisdiction/country:us/state:mi/government', null, '[]', '[]', '[]'),
  ('2026-11-01T00:00:00+00:00', '2026-11-01T00:00:00+00:00', '{}',
   'ocd-organization/2b6bf3c5-4c1d-5e2f-9a7b-8c9d0e1f2a31', 'House', 'lower',
   'ocd-jurisdiction/country:us/state:mi/government',
   'ocd-organization/1a5ae2b4-3b0c-5d1e-8f6a-7b8c9d0e1f20', '[]', '[]', '[]'),
  ('2026-11-01T00:00:00+00:00', '2026-11-01T00:00:00+00:00', '{}',
   'ocd-organization/3c7c04d6-5d2e-5f30-8b8c-9d0e1f2a3b42', 'Senate', 'upper',
   'ocd-jurisdiction/country:us/state:mi/government',
   'ocd-organization/1a5ae2b4-3b0c-5d1e-8f6a-7b8c9d0e1f20', '[]', '[]', '[]');

insert into os.opencivicdata_bill (created_at, updated_at, extras, id, identifier, title,
  classification, subject, from_organization_id, legislative_session_id, first_action_date,
  latest_action_date, latest_action_description, latest_passage_date, citations) values
  ('2026-11-01T00:00:00+00:00', '2026-11-01T00:00:00+00:00', '{}',
   'ocd-bill/7d3c1a10-2b4e-4f5a-9c6d-2023000000a1', 'SB 1',
   'Labor: hours and wages; minimum wage; modify.', '{bill}', '{}',
   'ocd-organization/3c7c04d6-5d2e-5f30-8b8c-9d0e1f2a3b42',
   '6b0bd3e2-6f1c-5c0e-9a51-6e1e8a9b2023', '2023-01-12', '2024-12-04',
   'Passed roll call # 640', '2024-12-03', '[]'),
  ('2026-11-01T00:00:00+00:00', '2026-11-01T00:00:00+00:00', '{}',
   'ocd-bill/8e4d2b21-3c5f-4a6b-8d7e-2025000000b1', 'HB 4001',
   'Taxation: income tax; deduction for tips; provide for.', '{bill}', '{}',
   'ocd-organization/2b6bf3c5-4c1d-5e2f-9a7b-8c9d0e1f2a31',
   '6b0bd3e2-6f1c-5c0e-9a51-6e1e8a9b2025', '2025-01-15', '2025-01-15',
   'Referred to Committee on Tax Policy', '', '[]');

insert into os.opencivicdata_billaction (id, description, date, classification, "order",
  bill_id, organization_id) values
  ('a1000000-0000-4000-8000-000000000001', 'Introduced by Senator Albert', '2023-01-12',
   '{introduction}', 0, 'ocd-bill/7d3c1a10-2b4e-4f5a-9c6d-2023000000a1',
   'ocd-organization/3c7c04d6-5d2e-5f30-8b8c-9d0e1f2a3b42'),
  ('a1000000-0000-4000-8000-000000000002', 'Passed roll call # 640', '2024-12-03',
   '{passage}', 1, 'ocd-bill/7d3c1a10-2b4e-4f5a-9c6d-2023000000a1',
   'ocd-organization/3c7c04d6-5d2e-5f30-8b8c-9d0e1f2a3b42'),
  ('a1000000-0000-4000-8000-000000000003', 'Introduced by Representative Witwer', '2025-01-15',
   '{introduction}', 0, 'ocd-bill/8e4d2b21-3c5f-4a6b-8d7e-2025000000b1',
   'ocd-organization/2b6bf3c5-4c1d-5e2f-9a7b-8c9d0e1f2a31'),
  ('a1000000-0000-4000-8000-000000000004', 'Referred to Committee on Tax Policy', '2025-01-15',
   '{referral-committee}', 1, 'ocd-bill/8e4d2b21-3c5f-4a6b-8d7e-2025000000b1',
   'ocd-organization/2b6bf3c5-4c1d-5e2f-9a7b-8c9d0e1f2a31');

insert into os.opencivicdata_billversion (id, note, date, extras, bill_id, classification)
  values ('b1000000-0000-4000-8000-000000000001', 'Introduced', '2023-01-12', '{}',
   'ocd-bill/7d3c1a10-2b4e-4f5a-9c6d-2023000000a1', '');
insert into os.opencivicdata_billversionlink (id, media_type, url, version_id) values
  ('c1000000-0000-4000-8000-000000000001', 'application/pdf',
   'https://www.legislature.mi.gov/documents/2023-2024/billintroduced/Senate/pdf/2023-SIB-0001.pdf',
   'b1000000-0000-4000-8000-000000000001');

-- The roll calls as the dump held them: each row of the journal one voter, counts = rows.
insert into os.opencivicdata_voteevent (created_at, updated_at, extras, id, identifier,
  motion_text, motion_classification, start_date, result, bill_id, bill_action_id,
  legislative_session_id, organization_id, "order", dedupe_key) values
  ('2026-11-01T00:00:00+00:00', '2026-11-01T00:00:00+00:00', '{}',
   'ocd-vote/d1000000-0000-4000-8000-0000000000a1', '640', 'Passed', '{passage}',
   '2024-12-03', 'pass', 'ocd-bill/7d3c1a10-2b4e-4f5a-9c6d-2023000000a1', null,
   '6b0bd3e2-6f1c-5c0e-9a51-6e1e8a9b2023',
   'ocd-organization/3c7c04d6-5d2e-5f30-8b8c-9d0e1f2a3b42', 0, null),
  ('2026-11-01T00:00:00+00:00', '2026-11-01T00:00:00+00:00', '{}',
   'ocd-vote/d1000000-0000-4000-8000-0000000000b1', '641', 'Amendment adopted',
   '{amendment-passage}', '2024-12-04', 'pass',
   'ocd-bill/7d3c1a10-2b4e-4f5a-9c6d-2023000000a1', null,
   '6b0bd3e2-6f1c-5c0e-9a51-6e1e8a9b2023',
   'ocd-organization/3c7c04d6-5d2e-5f30-8b8c-9d0e1f2a3b42', 1, null);

insert into os.opencivicdata_votecount (id, option, value, vote_event_id) values
  ('e1000000-0000-4000-8000-000000000001', 'yes', 2, 'ocd-vote/d1000000-0000-4000-8000-0000000000a1'),
  ('e1000000-0000-4000-8000-000000000002', 'no', 1, 'ocd-vote/d1000000-0000-4000-8000-0000000000a1'),
  ('e1000000-0000-4000-8000-000000000003', 'yes', 3, 'ocd-vote/d1000000-0000-4000-8000-0000000000b1'),
  ('e1000000-0000-4000-8000-000000000004', 'no', 1, 'ocd-vote/d1000000-0000-4000-8000-0000000000b1');

insert into os.opencivicdata_personvote (id, option, voter_name, note, vote_event_id, voter_id)
  values
  ('f1000000-0000-4000-8000-000000000001', 'yes', 'Geiss McMorrow Moss', '',
   'ocd-vote/d1000000-0000-4000-8000-0000000000a1', null),
  ('f1000000-0000-4000-8000-000000000002', 'yes', 'Albert', '',
   'ocd-vote/d1000000-0000-4000-8000-0000000000a1', null),
  ('f1000000-0000-4000-8000-000000000003', 'no', 'Bellino', '',
   'ocd-vote/d1000000-0000-4000-8000-0000000000a1', null),
  ('f1000000-0000-4000-8000-000000000004', 'yes', 'Bumstead Daley', '',
   'ocd-vote/d1000000-0000-4000-8000-0000000000b1', null),
  ('f1000000-0000-4000-8000-000000000005', 'yes', 'Albert', '',
   'ocd-vote/d1000000-0000-4000-8000-0000000000b1', null),
  ('f1000000-0000-4000-8000-000000000006', 'no', 'Bellino', '',
   'ocd-vote/d1000000-0000-4000-8000-0000000000b1', null);
