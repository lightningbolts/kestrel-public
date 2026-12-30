-- Test data for K-336 (services/ml/tests/test_k336_dashboard_parties.py), loaded after
-- dashboards_seed.sql and national_seed.sql. Synthetic names; tests only (AGENTS.md rule 10).
-- Counted as of 2026-11-20. docs/decisions/0408-senator-states-and-no-major-party-figures.md
--
-- U.S. Senate: Rio Sand (R), "FL, Class 1", with no district (as every senator), is prime
-- sponsor of S. 3-7 of the 119th Congress, with Oli Baker (D) as cosponsor: Congress has both
-- parties, so its bipartisan share stays.
-- Puerto Rico, 2025-2028 session, one chamber here: Ada Cruz and Bea Rios (PNP), Cid Vega (PPD).
-- P. de la C. 1-5: Cruz prime, Vega cosponsor; 6-7: Rios prime, Cruz cosponsor. No sponsor is a
-- Democrat or a Republican, so no bill can be bipartisan.

insert into core.people (id, full_name, sort_name, last_run_id) values
  ('00000000-0000-7000-8000-000000336001', 'Rio Sand', 'Sand, Rio', 904);
insert into core.person_roles (person_id, chamber_id, district_id, seat_label, party, start_date) values
  ('00000000-0000-7000-8000-000000336001', 'us-upper', null, 'FL, Class 1', 'Republican', '2019-01-03');

insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title,
                        classification, stage, introduced_on, last_action_on, content_hash, changed_at, last_run_id)
select 'ocd-jurisdiction/country:us/government', '00000000-0000-7000-8000-000000000119', 'us-upper', 'S', n, 'S. ' || n,
       'A bill relating to ports ' || n, '{bill}', 'introduced', '2025-01-06', '2025-01-20', '\x00', now(), 904
  from generate_series(3, 7) as n;
insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal)
select id, '00000000-0000-7000-8000-000000336001', 'Sand', 'primary', 1
  from core.bills where session_id = '00000000-0000-7000-8000-000000000119' and bill_type = 'S' and base_number >= 3;
insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal)
select id, '00000000-0000-7000-8000-000000000116', 'Baker', 'cosponsor', 2
  from core.bills where session_id = '00000000-0000-7000-8000-000000000119' and bill_type = 'S' and base_number >= 3;

insert into core.jurisdictions (id, kind, name, abbr, fips, timezone, legislature_name) values
  ('ocd-jurisdiction/country:us/territory:pr/government', 'territory', 'Puerto Rico', 'pr', '72', 'America/Puerto_Rico', 'Legislative Assembly of Puerto Rico');

insert into ingest.runs (id, adapter, jurisdiction_id, kind, status, started_at, finished_at, code_version)
overriding system value values
  (3361, 'openstates', 'ocd-jurisdiction/country:us/territory:pr/government', 'live', 'succeeded',
   '2026-11-20 05:00Z', '2026-11-20 05:20Z', 'test');

insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats) values
  ('pr-lower', 'ocd-jurisdiction/country:us/territory:pr/government', 'lower', 'House of Representatives', 'Representative', 3);

insert into core.sessions (id, jurisdiction_id, identifier, name, kind, bill_numbering, start_date, end_date) values
  ('00000000-0000-7000-8000-000000336025', 'ocd-jurisdiction/country:us/territory:pr/government', '2025-2028', '2025-2028 Session', 'regular', true, '2025-01-02', null);

insert into core.people (id, full_name, sort_name, last_run_id) values
  ('00000000-0000-7000-8000-000000336011', 'Ada Cruz', 'Cruz, Ada', 3361),
  ('00000000-0000-7000-8000-000000336012', 'Bea Rios', 'Rios, Bea', 3361),
  ('00000000-0000-7000-8000-000000336013', 'Cid Vega', 'Vega, Cid', 3361);
insert into core.person_roles (person_id, chamber_id, party, start_date) values
  ('00000000-0000-7000-8000-000000336011', 'pr-lower', 'Partido Nuevo Progresista', '2025-01-02'),
  ('00000000-0000-7000-8000-000000336012', 'pr-lower', 'Partido Nuevo Progresista', '2025-01-02'),
  ('00000000-0000-7000-8000-000000336013', 'pr-lower', 'Partido Popular Democrático', '2025-01-02');

insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title,
                        classification, stage, introduced_on, last_action_on, content_hash, changed_at, last_run_id)
select 'ocd-jurisdiction/country:us/territory:pr/government', '00000000-0000-7000-8000-000000336025', 'pr-lower',
       'PC', n, 'P. de la C. ' || n, 'An act relating to harbors ' || n, '{bill}', 'in_committee',
       '2025-02-03'::date + n, '2025-05-01'::date + n, '\x00', now(), 3361
  from generate_series(1, 7) as n;

insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal)
select b.id, case when b.base_number <= 5 then '00000000-0000-7000-8000-000000336011'
                  else '00000000-0000-7000-8000-000000336012' end::uuid, 'Sponsor', 'primary', 1
  from core.bills b where b.session_id = '00000000-0000-7000-8000-000000336025';
insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal)
select b.id, case when b.base_number <= 5 then '00000000-0000-7000-8000-000000336013'
                  else '00000000-0000-7000-8000-000000336011' end::uuid, 'Sponsor', 'cosponsor', 2
  from core.bills b where b.session_id = '00000000-0000-7000-8000-000000336025';
