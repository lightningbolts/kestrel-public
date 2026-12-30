-- Test data for K-318 (services/ml/tests/test_k318_dashboard_figures.py), loaded after
-- dashboards_seed.sql and national_seed.sql. Synthetic names; tests only (AGENTS.md rule 10).
-- Counted as of 2026-11-20. docs/decisions/0391-dashboard-sponsors-own-chamber-and-medians.md
--
-- Oklahoma, 2025 regular session.
--   House: Ann Reed (R), Bo Lane (D). Senate: Cy Moss (D), Di Park (R).
--   HB 1-6: Reed prime; each passed the House 10n days after introduction (median 35), and Moss,
--   the Senate floor author, was added as a primary sponsor after it passed (as Oklahoma does).
--   HB 7-11: Lane prime, in committee. SB 1-6: Moss prime, Park cosponsor; SB 1-3 passed the
--   Senate 7n days after introduction (median 14). SB 7-11: Park prime, in committee.
--   HR 1-5: simple resolutions, introduced and adopted the same day; HCR 1: a concurrent
--   resolution, adopted the same day. They stay out of the median days.
--   Kai Vale sat in the House in 2023 and in the Senate from 2025: SB 12-16, prime, are counted
--   under the Senate only.

insert into core.jurisdictions (id, kind, name, abbr, fips, timezone, legislature_name) values
  ('ocd-jurisdiction/country:us/state:ok/government', 'state', 'Oklahoma', 'ok', '40', 'America/Chicago', 'Oklahoma Legislature');

insert into ingest.runs (id, adapter, jurisdiction_id, kind, status, started_at, finished_at, code_version)
overriding system value values
  (3181, 'openstates', 'ocd-jurisdiction/country:us/state:ok/government', 'live', 'succeeded',
   '2026-11-20 05:00Z', '2026-11-20 05:20Z', 'test');

insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats) values
  ('ok-lower', 'ocd-jurisdiction/country:us/state:ok/government', 'lower', 'House of Representatives', 'Representative', 2),
  ('ok-upper', 'ocd-jurisdiction/country:us/state:ok/government', 'upper', 'Senate', 'Senator', 3);

insert into core.sessions (id, jurisdiction_id, identifier, name, kind, bill_numbering, start_date, end_date) values
  ('00000000-0000-7000-8000-000000318025', 'ocd-jurisdiction/country:us/state:ok/government', '2025', '2025 Regular Session', 'regular', true, '2025-02-03', '2025-05-30');

insert into core.people (id, full_name, sort_name, last_run_id) values
  ('00000000-0000-7000-8000-000000318001', 'Ann Reed', 'Reed, Ann', 3181),
  ('00000000-0000-7000-8000-000000318002', 'Bo Lane', 'Lane, Bo', 3181),
  ('00000000-0000-7000-8000-000000318003', 'Cy Moss', 'Moss, Cy', 3181),
  ('00000000-0000-7000-8000-000000318004', 'Di Park', 'Park, Di', 3181),
  ('00000000-0000-7000-8000-000000318005', 'Kai Vale', 'Vale, Kai', 3181);
insert into core.person_roles (person_id, chamber_id, party, start_date, end_date) values
  ('00000000-0000-7000-8000-000000318001', 'ok-lower', 'Republican', '2025-01-01', null),
  ('00000000-0000-7000-8000-000000318002', 'ok-lower', 'Democratic', '2025-01-01', null),
  ('00000000-0000-7000-8000-000000318003', 'ok-upper', 'Democratic', '2025-01-01', null),
  ('00000000-0000-7000-8000-000000318004', 'ok-upper', 'Republican', '2025-01-01', null),
  ('00000000-0000-7000-8000-000000318005', 'ok-lower', 'Republican', '2023-01-01', '2025-01-01'),
  ('00000000-0000-7000-8000-000000318005', 'ok-upper', 'Republican', '2025-01-01', null);

insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title,
                        classification, stage, introduced_on, last_action_on, content_hash, changed_at, last_run_id)
select 'ocd-jurisdiction/country:us/state:ok/government', '00000000-0000-7000-8000-000000318025',
       case when t in ('HB', 'HR', 'HCR') then 'ok-lower' else 'ok-upper' end, t, n, t || ' ' || n,
       'An act relating to roads ' || t || n,
       case t when 'HR' then '{resolution}'::text[] when 'HCR' then '{concurrent resolution}'
              else '{bill}' end,
       case when t = 'HB' and n <= 6 then 'in_second_chamber'
            when t = 'SB' and n <= 3 then 'passed_origin'
            when t in ('HR', 'HCR') then 'passed_origin'
            else 'in_committee' end,
       '2025-02-03'::date + n, '2025-05-01'::date + n, '\x00', now(), 3181
  from (values ('HB', 11), ('SB', 16), ('HR', 5), ('HCR', 1)) as k(t, m),
       generate_series(1, m) as n;

-- Introduction, then passage in the origin chamber: HB n after 10n days, SB n after 7n days,
-- the resolutions on the day they were introduced.
insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, actor, description, classification,
                               action_hash, last_run_id)
select b.id, 1, b.introduced_on, b.origin_chamber_id, 'chamber', 'First reading.', '{introduction}',
       sha256(convert_to(b.id::text || 'intro', 'UTF8')), 3181
  from core.bills b where b.session_id = '00000000-0000-7000-8000-000000318025';
insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, actor, description, classification,
                               action_hash, last_run_id)
select b.id, 2,
       b.introduced_on + case b.bill_type when 'HB' then 10 * b.base_number
                                          when 'SB' then 7 * b.base_number else 0 end,
       b.origin_chamber_id, 'chamber', 'Third reading, measure passed.', '{passage}',
       sha256(convert_to(b.id::text || 'pass', 'UTF8')), 3181
  from core.bills b
 where b.session_id = '00000000-0000-7000-8000-000000318025' and b.stage <> 'in_committee';

-- Prime sponsors. HB 1-6 also name the Senate author (Moss) as primary after House passage.
insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal, added_on)
select b.id,
       case when b.bill_type = 'HB' and b.base_number <= 6 then '00000000-0000-7000-8000-000000318001'
            when b.bill_type = 'HB' then '00000000-0000-7000-8000-000000318002'
            when b.bill_type = 'SB' and b.base_number <= 6 then '00000000-0000-7000-8000-000000318003'
            when b.bill_type = 'SB' and b.base_number <= 11 then '00000000-0000-7000-8000-000000318004'
            else '00000000-0000-7000-8000-000000318005' end::uuid,
       'Sponsor', 'primary', 1, b.introduced_on
  from core.bills b
 where b.session_id = '00000000-0000-7000-8000-000000318025' and b.bill_type in ('HB', 'SB');
insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal, added_on)
select b.id, '00000000-0000-7000-8000-000000318003', 'Moss', 'primary', 2, b.introduced_on + 10 * b.base_number + 1
  from core.bills b
 where b.session_id = '00000000-0000-7000-8000-000000318025' and b.bill_type = 'HB' and b.base_number <= 6;
insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal, added_on)
select b.id, '00000000-0000-7000-8000-000000318004', 'Park', 'cosponsor', 2, b.introduced_on
  from core.bills b
 where b.session_id = '00000000-0000-7000-8000-000000318025' and b.bill_type = 'SB' and b.base_number <= 6;
