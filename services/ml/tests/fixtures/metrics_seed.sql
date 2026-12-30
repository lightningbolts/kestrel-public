-- Test data for the K-59 dashboard metrics and map modes, loaded after dashboards_seed.sql and
-- national_seed.sql (services/ml/tests/test_dashboard_metrics.py, apps/web/test/dashboards.test.tsx).
-- Synthetic names; tests only (AGENTS.md rule 10). Counted as of 2026-11-20.
--
-- Montana, 2025 regular session (closed), 40 bills; 2023 regular session, 20 bills.
--   House: Amy Bell (D), Carl Dunn (R), Dora Fox (D), Evan Gale (R). Senate: Eve Frost (D),
--   Gil Hart (R). Prime sponsor of HB n by n mod 4 (1 Bell, 2 Dunn, 3 Fox, 0 Gale); SB n odd
--   Frost, even Hart.
--   Titles: HB 1-12 school (Education), HB 13-18 property tax (Taxes), HB 19-30 criminal
--   sentencing (Crime and courts), SB 1-10 rental housing (Housing). 2023: HB 1-10 school,
--   HB 11-20 criminal. So shares against 2023: Education -20.0, Taxes +15.0, Crime -20.0,
--   Housing +25.0 (the rising topic).
--   Stages: HB 1-6 enacted, HB 7-10 in the second chamber, HB 19-22 passed committee, other HBs
--   in committee; SB 1-4 passed the Senate, SB 5-10 introduced.
--   HB n passed the House 10n days after introduction (median 55), SB n the Senate 4n days after
--   (median 10); both chambers 35.
--   Referrals: HB 1-18 Taxation (10 reported out by the House passing them), HB 19-30 Judiciary
--   (HB 19-22 reported), SB 1-10 Finance (SB 1-4 reported by passage; SB 5's report names
--   Judiciary, so it does not count for Finance).
--   Cosponsors: HB 1-10 and SB 1-5 have one from the other party, HB 11-20 one from the same
--   party. Bipartisan: House 10 of 20 (50.0), Senate 5 of 5, both 15 of 25 (60.0).
--   HB 1-2 had an action on 2026-11-17 (the last 7 days).

insert into core.jurisdictions (id, kind, name, abbr, fips, timezone, legislature_name) values
  ('ocd-jurisdiction/country:us/state:mt/government', 'state', 'Montana', 'mt', '30', 'America/Denver', 'Montana Legislature');

insert into ingest.runs (id, adapter, jurisdiction_id, kind, status, started_at, finished_at, code_version)
overriding system value values
  (921, 'openstates', 'ocd-jurisdiction/country:us/state:mt/government', 'live', 'succeeded',
   '2026-11-20 05:00Z', '2026-11-20 05:20Z', 'test');

insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats) values
  ('mt-lower', 'ocd-jurisdiction/country:us/state:mt/government', 'lower', 'House of Representatives', 'Representative', 4),
  ('mt-upper', 'ocd-jurisdiction/country:us/state:mt/government', 'upper', 'Senate', 'Senator', 2);

insert into core.sessions (id, jurisdiction_id, identifier, name, kind, bill_numbering, start_date, end_date) values
  ('00000000-0000-7000-8000-0000000b2025', 'ocd-jurisdiction/country:us/state:mt/government', '2025', '2025 Regular Session', 'regular', true, '2025-01-06', '2025-04-30'),
  ('00000000-0000-7000-8000-0000000b2023', 'ocd-jurisdiction/country:us/state:mt/government', '2023', '2023 Regular Session', 'regular', true, '2023-01-02', '2023-04-28');

insert into core.people (id, full_name, sort_name, last_run_id) values
  ('00000000-0000-7000-8000-0000000b0001', 'Amy Bell', 'Bell, Amy', 921),
  ('00000000-0000-7000-8000-0000000b0002', 'Carl Dunn', 'Dunn, Carl', 921),
  ('00000000-0000-7000-8000-0000000b0003', 'Dora Fox', 'Fox, Dora', 921),
  ('00000000-0000-7000-8000-0000000b0004', 'Evan Gale', 'Gale, Evan', 921),
  ('00000000-0000-7000-8000-0000000b0005', 'Eve Frost', 'Frost, Eve', 921),
  ('00000000-0000-7000-8000-0000000b0006', 'Gil Hart', 'Hart, Gil', 921);
insert into core.person_roles (person_id, chamber_id, party, start_date) values
  ('00000000-0000-7000-8000-0000000b0001', 'mt-lower', 'Democratic', '2025-01-06'),
  ('00000000-0000-7000-8000-0000000b0002', 'mt-lower', 'Republican', '2025-01-06'),
  ('00000000-0000-7000-8000-0000000b0003', 'mt-lower', 'Democratic', '2025-01-06'),
  ('00000000-0000-7000-8000-0000000b0004', 'mt-lower', 'Republican', '2025-01-06'),
  ('00000000-0000-7000-8000-0000000b0005', 'mt-upper', 'Democratic', '2025-01-06'),
  ('00000000-0000-7000-8000-0000000b0006', 'mt-upper', 'Republican', '2025-01-06');

insert into core.committees (id, jurisdiction_id, chamber_id, name, kind, source_key) values
  ('00000000-0000-7000-8000-0000000c00b1', 'ocd-jurisdiction/country:us/state:mt/government', 'mt-lower', 'Judiciary', 'policy', 'test/mt-house-jud'),
  ('00000000-0000-7000-8000-0000000c00b2', 'ocd-jurisdiction/country:us/state:mt/government', 'mt-lower', 'Taxation', 'policy', 'test/mt-house-tax'),
  ('00000000-0000-7000-8000-0000000c00b3', 'ocd-jurisdiction/country:us/state:mt/government', 'mt-upper', 'Finance and Claims', 'fiscal', 'test/mt-senate-fin');

-- 2025: HB 1-30 and SB 1-10.
insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title,
                        stage, introduced_on, last_action_on, content_hash, changed_at, last_run_id)
select 'ocd-jurisdiction/country:us/state:mt/government', '00000000-0000-7000-8000-0000000b2025', 'mt-lower', 'HB',
       n, 'HB ' || n,
       case when n <= 12 then 'An act providing school funding ' || n
            when n <= 18 then 'An act revising property tax rates ' || n
            else 'An act revising criminal sentencing ' || n end,
       case when n <= 6 then 'enacted' when n <= 10 then 'in_second_chamber'
            when n between 19 and 22 then 'passed_committee' else 'in_committee' end,
       '2025-01-06'::date + n, '2025-04-20'::date + n, '\x00', now(), 921
  from generate_series(1, 30) as n;
insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title,
                        stage, introduced_on, last_action_on, content_hash, changed_at, last_run_id)
select 'ocd-jurisdiction/country:us/state:mt/government', '00000000-0000-7000-8000-0000000b2025', 'mt-upper', 'SB',
       n, 'SB ' || n, 'An act concerning rental housing for tenants ' || n,
       case when n <= 4 then 'passed_origin' else 'introduced' end,
       '2025-01-06'::date + n, '2025-03-01'::date + n, '\x00', now(), 921
  from generate_series(1, 10) as n;
-- 2023: HB 1-20.
insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title,
                        stage, introduced_on, last_action_on, content_hash, changed_at, last_run_id)
select 'ocd-jurisdiction/country:us/state:mt/government', '00000000-0000-7000-8000-0000000b2023', 'mt-lower', 'HB',
       n, 'HB ' || n,
       case when n <= 10 then 'An act on school safety ' || n else 'An act on criminal penalties ' || n end,
       'dead', '2023-01-02'::date + n, '2023-03-01'::date + n, '\x00', now(), 921
  from generate_series(1, 20) as n;

-- Referrals the day after introduction.
insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, actor, committee_id, description, classification,
                               action_hash, last_run_id)
select b.id, 2, b.introduced_on + 1, b.origin_chamber_id, 'committee',
       case when b.bill_type = 'SB' then '00000000-0000-7000-8000-0000000c00b3'::uuid
            when b.base_number <= 18 then '00000000-0000-7000-8000-0000000c00b2'::uuid
            else '00000000-0000-7000-8000-0000000c00b1'::uuid end,
       'Referred to committee.', '{referral-committee}', sha256(convert_to(b.id::text || 'ref', 'UTF8')), 921
  from core.bills b where b.session_id = '00000000-0000-7000-8000-0000000b2025';
-- Judiciary reports HB 19-22 out, without naming itself on the action.
insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, actor, description, classification,
                               action_hash, last_run_id)
select b.id, 3, b.introduced_on + 5, 'mt-lower', 'committee', 'Committee report, do pass.',
       '{committee-passage-favorable}', sha256(convert_to(b.id::text || 'rep', 'UTF8')), 921
  from core.bills b
 where b.session_id = '00000000-0000-7000-8000-0000000b2025' and b.bill_type = 'HB' and b.base_number between 19 and 22;
-- A report on SB 5 that names another committee (Judiciary): it does not take SB 5 out of
-- Finance, so Finance still reports 4 of 10 (decision 0070).
insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, actor, committee_id, description, classification,
                               action_hash, last_run_id)
select b.id, 3, b.introduced_on + 6, 'mt-upper', 'committee', '00000000-0000-7000-8000-0000000c00b1',
       'Committee report, do pass.', '{committee-passage}', sha256(convert_to(b.id::text || 'other', 'UTF8')), 921
  from core.bills b
 where b.session_id = '00000000-0000-7000-8000-0000000b2025' and b.bill_type = 'SB' and b.base_number = 5;
-- Passage in the origin chamber: HB n after 10n days, SB n after 4n days.
insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, actor, description, classification,
                               action_hash, last_run_id)
select b.id, 4, b.introduced_on + case when b.bill_type = 'HB' then 10 else 4 end * b.base_number,
       b.origin_chamber_id, 'chamber', 'Third reading, passed.', '{passage}',
       sha256(convert_to(b.id::text || 'pass', 'UTF8')), 921
  from core.bills b
 where b.session_id = '00000000-0000-7000-8000-0000000b2025'
   and ((b.bill_type = 'HB' and b.base_number <= 10) or (b.bill_type = 'SB' and b.base_number <= 4));
-- HB 1-2 took effect in the last 7 days.
insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, actor, description, action_hash, last_run_id)
select b.id, 9, '2026-11-17', null, 'other', 'Effective date.', sha256(convert_to(b.id::text || 'eff', 'UTF8')), 921
  from core.bills b
 where b.session_id = '00000000-0000-7000-8000-0000000b2025' and b.bill_type = 'HB' and b.base_number <= 2;

-- Prime sponsors.
insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal)
select b.id,
       ('00000000-0000-7000-8000-0000000b000' || (case
          when b.bill_type = 'SB' then 5 + (1 - b.base_number % 2)
          when b.base_number % 4 = 0 then 4
          else b.base_number % 4 end)::text)::uuid,
       'Sponsor', 'primary', 1
  from core.bills b where b.session_id = '00000000-0000-7000-8000-0000000b2025';
-- Cosponsors: from the other party on HB 1-10 and SB 1-5, from the same party on HB 11-20.
insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal)
select b.id,
       ('00000000-0000-7000-8000-0000000b000' || (case
          when b.bill_type = 'SB' then 5 + b.base_number % 2
          when b.base_number <= 10 then case when b.base_number % 2 = 1 then 2 else 1 end
          else case b.base_number % 4 when 1 then 3 when 3 then 1 when 2 then 4 else 2 end
        end)::text)::uuid,
       'Cosponsor', 'cosponsor', 2
  from core.bills b
 where b.session_id = '00000000-0000-7000-8000-0000000b2025'
   and ((b.bill_type = 'HB' and b.base_number <= 20) or (b.bill_type = 'SB' and b.base_number <= 5));
