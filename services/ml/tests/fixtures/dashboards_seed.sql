-- Test data for the K-11 dashboard tests (services/ml/tests/test_dashboards.py and
-- apps/web/test/dashboards.test.tsx). Loaded as the local superuser into an empty scratch
-- database, standing in for the normalizer, the only writer of core (AGENTS.md rule 2).
-- Synthetic names and square district shapes; tests only (rule 10). Counted as of 2026-11-20.
--
-- What the tests expect from it:
--   Washington 2025-2026: 24 House bills (6 passed both chambers) and 6 Senate bills; 15 bills
--   with topics; the House sponsors and committees have 24 bills behind them (a chart), the
--   Senate ones 6 (a table). 2023-2024: 5 bills, 2 passed. House seats D 3, R 3; Senate D 2, R 1.
--   Congress 119: 6 House bills and 2 Senate bills (2 enacted); 118: 3 bills. House D 3, R 2;
--   Senate D 2. Three House roll calls give Democrats 83.3% unity over 2 roll calls and
--   Republicans 100.0% over 2.

insert into ingest.runs (id, adapter, jurisdiction_id, kind, status, started_at, finished_at, code_version)
overriding system value values
  (901, 'wa-wslws', null, 'live', 'succeeded', '2026-11-19 17:55Z', '2026-11-19 18:00Z', 'test'),
  (902, 'openstates-people', null, 'backfill', 'succeeded', '2026-11-18 09:00Z', '2026-11-18 09:05Z', 'test'),
  (903, 'govinfo-billstatus', null, 'backfill', 'succeeded', '2026-11-18 10:00Z', '2026-11-18 11:00Z', 'test'),
  (904, 'congress-legislators', null, 'backfill', 'succeeded', '2026-11-18 08:00Z', '2026-11-18 08:01Z', 'test'),
  (905, 'us-votes', null, 'live', 'succeeded', '2026-11-19 20:00Z', '2026-11-19 20:02Z', 'test'),
  (906, 'census-tiger', null, 'backfill', 'succeeded', '2026-11-17 07:00Z', '2026-11-17 07:30Z', 'test'),
  (907, 'wa-wslws', null, 'live', 'failed', '2026-11-20 06:00Z', '2026-11-20 06:01Z', 'test');

insert into core.jurisdictions (id, kind, name, abbr, fips, timezone, legislature_name) values
  ('ocd-jurisdiction/country:us/state:wa/government', 'state', 'Washington', 'wa', '53', 'America/Los_Angeles', 'Washington State Legislature'),
  ('ocd-jurisdiction/country:us/government', 'federal', 'United States', 'us', null, 'America/New_York', 'Congress');

insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats) values
  ('wa-lower', 'ocd-jurisdiction/country:us/state:wa/government', 'lower', 'House of Representatives', 'Representative', 6),
  ('wa-upper', 'ocd-jurisdiction/country:us/state:wa/government', 'upper', 'Senate', 'Senator', 3),
  ('us-lower', 'ocd-jurisdiction/country:us/government', 'lower', 'House of Representatives', 'Representative', 5),
  ('us-upper', 'ocd-jurisdiction/country:us/government', 'upper', 'Senate', 'Senator', 2);

insert into core.sessions (id, jurisdiction_id, identifier, name, kind, bill_numbering, start_date, end_date) values
  ('00000000-0000-7000-8000-000000000a25', 'ocd-jurisdiction/country:us/state:wa/government', '2025-2026', '2025-26 session', 'biennium', true, '2025-01-13', null),
  ('00000000-0000-7000-8000-000000000a23', 'ocd-jurisdiction/country:us/state:wa/government', '2023-2024', '2023-24 session', 'biennium', true, '2023-01-09', '2024-12-31'),
  ('00000000-0000-7000-8000-000000000119', 'ocd-jurisdiction/country:us/government', '119', '119th Congress', 'congress', true, '2025-01-03', '2027-01-03'),
  ('00000000-0000-7000-8000-000000000118', 'ocd-jurisdiction/country:us/government', '118', '118th Congress', 'congress', true, '2023-01-03', '2025-01-03'),
  ('00000000-0000-7000-8000-000000000120', 'ocd-jurisdiction/country:us/government', '120', '120th Congress', 'congress', true, '2027-01-03', '2029-01-03');

-- Districts: squares inside Washington. wa-lower and wa-upper share legislative districts 1 to 3;
-- us-lower has WA-1 to WA-5. A retired plan (2012) must not be drawn.
insert into core.districts (id, chamber_id, plan_year, valid_from, valid_to, code, name, seats, geom, centroid)
select ('00000000-0000-7000-8000-0000000d' || lpad(n::text, 4, '0'))::uuid, ch, 2022, '2022-01-01', null, code,
       name, seats,
       ST_GeogFromText(format('MULTIPOLYGON(((%s %s,%s %s,%s %s,%s %s,%s %s)))',
         x, 46, x + 1.5, 46, x + 1.5, 48, x, 48, x, 46)),
       ST_GeogFromText(format('POINT(%s 47)', x + 0.75))
  from (values
    (1, 'wa-lower', '1', 'Legislative District 1', 2, -123.5),
    (2, 'wa-lower', '2', 'Legislative District 2', 2, -122.0),
    (3, 'wa-lower', '3', 'Legislative District 3', 2, -120.5),
    (11, 'wa-upper', '1', 'Legislative District 1', 1, -123.5),
    (12, 'wa-upper', '2', 'Legislative District 2', 1, -122.0),
    (13, 'wa-upper', '3', 'Legislative District 3', 1, -120.5),
    (21, 'us-lower', 'WA-1', 'Congressional District 1', 1, -124.0),
    (22, 'us-lower', 'WA-2', 'Congressional District 2', 1, -122.5),
    (23, 'us-lower', 'WA-3', 'Congressional District 3', 1, -121.0),
    (24, 'us-lower', 'WA-4', 'Congressional District 4', 1, -119.5),
    (25, 'us-lower', 'WA-5', 'Congressional District 5', 1, -118.0)
  ) as d(n, ch, code, name, seats, x);
insert into core.districts (id, chamber_id, plan_year, valid_from, valid_to, code, name, seats, geom, centroid)
values ('00000000-0000-7000-8000-0000000d0099', 'wa-lower', 2012, '2012-01-01', '2022-01-01', '1', 'Legislative District 1', 2,
        ST_GeogFromText('MULTIPOLYGON(((-123 46,-122 46,-122 47,-123 47,-123 46)))'), ST_GeogFromText('POINT(-122.5 46.5)'));

-- People: p01-p06 Washington House, p07-p09 Washington Senate, p11-p15 U.S. House, p16-p17
-- U.S. Senate, p18 a former Washington representative whose role has ended.
insert into core.people (id, full_name, sort_name, last_run_id)
select ('00000000-0000-7000-8000-0000000001' || lpad(n::text, 2, '0'))::uuid, name, sort, run
  from (values
    (1, 'Ana Moreno', 'Moreno, Ana', 902), (2, 'Ben Ortiz', 'Ortiz, Ben', 902),
    (3, 'Cal Park', 'Park, Cal', 902), (4, 'Dee Quinn', 'Quinn, Dee', 902),
    (5, 'Eli Ross', 'Ross, Eli', 902), (6, 'Fay Shaw', 'Shaw, Fay', 902),
    (7, 'Gus Tate', 'Tate, Gus', 902), (8, 'Hal Upton', 'Upton, Hal', 902),
    (9, 'Ivy Vance', 'Vance, Ivy', 902),
    (11, 'Jo Ward', 'Ward, Jo', 904), (12, 'Kim Xu', 'Xu, Kim', 904), (13, 'Lee Young', 'Young, Lee', 904),
    (14, 'Max Zane', 'Zane, Max', 904), (15, 'Ned Abel', 'Abel, Ned', 904),
    (16, 'Oli Baker', 'Baker, Oli', 904), (17, 'Pat Cole', 'Cole, Pat', 904),
    (18, 'Quin Dale', 'Dale, Quin', 902)
  ) as p(n, name, sort, run);

insert into core.person_roles (person_id, chamber_id, district_id, seat_label, party, start_date, end_date, end_reason)
select ('00000000-0000-7000-8000-0000000001' || lpad(p::text, 2, '0'))::uuid, ch,
       case when d is null then null else ('00000000-0000-7000-8000-0000000d' || lpad(d::text, 4, '0'))::uuid end,
       seat, party, start_on::date, end_on::date, reason
  from (values
    (1, 'wa-lower', 1, 'Position 1', 'Democratic', '2023-01-09', null, null),
    (2, 'wa-lower', 1, 'Position 2', 'Democratic', '2023-01-09', null, null),
    (3, 'wa-lower', 2, 'Position 1', 'Republican', '2023-01-09', null, null),
    (4, 'wa-lower', 2, 'Position 2', 'Republican', '2023-01-09', null, null),
    (5, 'wa-lower', 3, 'Position 1', 'Democratic', '2023-01-09', null, null),
    (6, 'wa-lower', 3, 'Position 2', 'Republican', '2025-01-13', null, null),
    (18, 'wa-lower', null, 'Position 2', 'Democratic', '2019-01-14', '2025-01-13', 'term_end'),
    (7, 'wa-upper', 11, null, 'Democratic', '2021-01-11', null, null),
    (8, 'wa-upper', 12, null, 'Republican', '2021-01-11', null, null),
    (9, 'wa-upper', 13, null, 'Democratic', '2023-01-09', null, null),
    (11, 'us-lower', 21, null, 'Democratic', '2019-01-03', null, null),
    (12, 'us-lower', 22, null, 'Republican', '2021-01-03', null, null),
    (13, 'us-lower', 23, null, 'Democratic', '2023-01-03', null, null),
    (14, 'us-lower', 24, null, 'Republican', '2015-01-03', null, null),
    (15, 'us-lower', 25, null, 'Democratic', '2025-01-03', null, null),
    (16, 'us-upper', null, 'WA, Class 1', 'Democratic', '2001-01-03', null, null),
    (17, 'us-upper', null, 'WA, Class 3', 'Democratic', '1993-01-05', null, null)
  ) as r(p, ch, d, seat, party, start_on, end_on, reason);

insert into core.committees (id, jurisdiction_id, chamber_id, name, kind, source_key) values
  ('00000000-0000-7000-8000-0000000c0001', 'ocd-jurisdiction/country:us/state:wa/government', 'wa-lower', 'Appropriations', 'fiscal', 'test/wa-house-app'),
  ('00000000-0000-7000-8000-0000000c0002', 'ocd-jurisdiction/country:us/state:wa/government', 'wa-lower', 'Education', 'policy', 'test/wa-house-ed'),
  ('00000000-0000-7000-8000-0000000c0003', 'ocd-jurisdiction/country:us/state:wa/government', 'wa-upper', 'Ways and Means', 'fiscal', 'test/wa-senate-wm'),
  ('00000000-0000-7000-8000-0000000c0011', 'ocd-jurisdiction/country:us/government', 'us-lower', 'Judiciary Committee', 'policy', 'test/us-house-jud');

insert into core.topics (id, name) values ('education', 'Education'), ('tax', 'Taxes');

-- Washington 2025-2026: HB 1001-1024 and SB 5001-5006.
insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title,
                        stage, introduced_on, last_action_on, content_hash, changed_at, last_run_id)
select 'ocd-jurisdiction/country:us/state:wa/government', '00000000-0000-7000-8000-000000000a25', 'wa-lower', 'HB',
       1000 + n, 'HB ' || (1000 + n), 'Concerning test subject ' || n,
       case when n <= 6 then 'passed_both' else 'in_committee' end,
       '2025-01-13'::date + n, '2025-04-01'::date + n, '\x00', now(), 901
  from generate_series(1, 24) as n;
insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title,
                        stage, introduced_on, last_action_on, content_hash, changed_at, last_run_id)
select 'ocd-jurisdiction/country:us/state:wa/government', '00000000-0000-7000-8000-000000000a25', 'wa-upper', 'SB',
       5000 + n, 'SB ' || (5000 + n), 'Concerning senate subject ' || n, 'in_committee',
       '2025-01-14'::date + n, '2025-02-01'::date + n, '\x00', now(), 901
  from generate_series(1, 6) as n;
-- Washington 2023-2024: five bills, the first two passed.
insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title,
                        stage, introduced_on, last_action_on, content_hash, changed_at, last_run_id)
select 'ocd-jurisdiction/country:us/state:wa/government', '00000000-0000-7000-8000-000000000a23', 'wa-lower', 'HB',
       1000 + n, 'HB ' || (1000 + n), 'Concerning earlier subject ' || n,
       case when n <= 2 then 'enacted' else 'dead' end,
       '2023-01-10'::date + n, '2023-04-20'::date + n, '\x00', now(), 901
  from generate_series(1, 5) as n;

-- Congress 119: H.R. 1-6 and S. 1-2 (H.R. 1 and 2 enacted); 118: H.R. 1-3 (H.R. 1 enacted).
insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title,
                        stage, introduced_on, last_action_on, content_hash, changed_at, last_run_id)
select 'ocd-jurisdiction/country:us/government', s, ch, t, n, label || ' ' || n, 'A federal test bill ' || label || n,
       stage, intro::date + n, last::date + n, '\x00', now(), 903
  from (values
    ('00000000-0000-7000-8000-000000000119'::uuid, 'us-lower', 'HR', 'H.R.', 1, 'enacted', '2025-01-06', '2025-06-01'),
    ('00000000-0000-7000-8000-000000000119'::uuid, 'us-lower', 'HR', 'H.R.', 2, 'enacted', '2025-01-06', '2025-06-01'),
    ('00000000-0000-7000-8000-000000000119'::uuid, 'us-lower', 'HR', 'H.R.', 3, 'passed_origin', '2025-01-06', '2025-05-01'),
    ('00000000-0000-7000-8000-000000000119'::uuid, 'us-lower', 'HR', 'H.R.', 4, 'in_committee', '2025-01-06', '2025-02-01'),
    ('00000000-0000-7000-8000-000000000119'::uuid, 'us-lower', 'HR', 'H.R.', 5, 'in_committee', '2025-01-06', '2025-02-01'),
    ('00000000-0000-7000-8000-000000000119'::uuid, 'us-lower', 'HR', 'H.R.', 6, 'introduced', '2025-01-06', '2025-01-20'),
    ('00000000-0000-7000-8000-000000000119'::uuid, 'us-upper', 'S', 'S.', 1, 'in_committee', '2025-01-06', '2025-03-01'),
    ('00000000-0000-7000-8000-000000000119'::uuid, 'us-upper', 'S', 'S.', 2, 'introduced', '2025-01-06', '2025-01-20'),
    ('00000000-0000-7000-8000-000000000118'::uuid, 'us-lower', 'HR', 'H.R.', 1, 'enacted', '2023-01-05', '2023-06-01'),
    ('00000000-0000-7000-8000-000000000118'::uuid, 'us-lower', 'HR', 'H.R.', 2, 'dead', '2023-01-05', '2023-03-01'),
    ('00000000-0000-7000-8000-000000000118'::uuid, 'us-lower', 'HR', 'H.R.', 3, 'dead', '2023-01-05', '2023-03-01')
  ) as b(s, ch, t, label, n, stage, intro, last);

-- Passage actions: one in each chamber for every bill that passed both, the second on the day
-- the bill counts as passed.
insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, actor, description, classification, action_hash, last_run_id)
select b.id, k, case k when 1 then b.introduced_on + 30 else b.last_action_on - 1 end,
       case k when 1 then b.origin_chamber_id else replace(b.origin_chamber_id, 'lower', 'upper') end,
       'chamber', 'Third reading, passed.', '{passage}', sha256(convert_to(b.id::text || k, 'UTF8')), b.last_run_id
  from core.bills b cross join generate_series(1, 2) as k
 where b.stage in ('passed_both', 'enacted');

-- Committee actions: odd House bills in Appropriations, even ones in Education, Senate bills in
-- Ways and Means, and H.R. 1-4 of the 119th Congress in Judiciary.
insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, actor, committee_id, description, action_hash, last_run_id)
select b.id, 10, b.introduced_on + 10, b.origin_chamber_id, 'committee',
       case when b.origin_chamber_id = 'wa-upper' then '00000000-0000-7000-8000-0000000c0003'::uuid
            when b.origin_chamber_id = 'us-lower' then '00000000-0000-7000-8000-0000000c0011'::uuid
            when b.base_number % 2 = 1 then '00000000-0000-7000-8000-0000000c0001'::uuid
            else '00000000-0000-7000-8000-0000000c0002'::uuid end,
       'Public hearing in committee.', sha256(convert_to(b.id::text || 'committee', 'UTF8')), b.last_run_id
  from core.bills b
 where (b.session_id = '00000000-0000-7000-8000-000000000a25')
    or (b.session_id = '00000000-0000-7000-8000-000000000119' and b.bill_type = 'HR' and b.base_number <= 4);

-- Prime sponsors. Washington House bills rotate among p01-p04, Senate bills among p07-p09;
-- federal House bills among p11-p15 and Senate bills go to p16.
insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal)
select b.id,
       ('00000000-0000-7000-8000-0000000001' || lpad((case
          when b.origin_chamber_id = 'wa-lower' then 1 + b.base_number % 4
          when b.origin_chamber_id = 'wa-upper' then 7 + b.base_number % 3
          when b.origin_chamber_id = 'us-lower' then 11 + b.base_number % 5
          else 16 end)::text, 2, '0'))::uuid,
       'Sponsor', 'primary', 1
  from core.bills b;

-- Topics: HB 1001-1012 are Education; HB 1001-1003 are also Taxes.
insert into core.bill_topics (bill_id, topic_id, source)
select id, 'education', 'manual' from core.bills
 where session_id = '00000000-0000-7000-8000-000000000a25' and bill_type = 'HB' and base_number <= 1012;
insert into core.bill_topics (bill_id, topic_id, source)
select id, 'tax', 'manual' from core.bills
 where session_id = '00000000-0000-7000-8000-000000000a25' and bill_type = 'HB' and base_number <= 1003;

-- Three House roll calls on H.R. 1-3 of the 119th Congress, and one committee vote that party
-- unity leaves out.
insert into core.votes (id, session_id, chamber_id, bill_id, committee_id, voted_on, motion, motion_kind, threshold, record_kind,
                        result, source_key, last_run_id)
select ('00000000-0000-7000-8000-0000000e000' || n)::uuid, '00000000-0000-7000-8000-000000000119', 'us-lower',
       (select id from core.bills where session_id = '00000000-0000-7000-8000-000000000119' and bill_type = 'HR' and base_number = least(n, 3)),
       case when n = 4 then '00000000-0000-7000-8000-0000000c0011'::uuid end,
       '2025-03-01'::date + n, 'On passage', 'passage', 'majority_voting', 'roll_call', 'pass', 'test/vote/' || n, 905
  from generate_series(1, 4) as n;
insert into core.vote_casts (vote_id, person_id, name_raw, position, party_at_vote)
select ('00000000-0000-7000-8000-0000000e000' || v)::uuid, ('00000000-0000-7000-8000-0000000001' || p)::uuid, 'Member', pos, party
  from (values
    (1, '11', 'aye', 'D'), (1, '13', 'aye', 'D'), (1, '15', 'aye', 'D'), (1, '12', 'nay', 'R'), (1, '14', 'nay', 'R'),
    (2, '11', 'aye', 'D'), (2, '13', 'aye', 'D'), (2, '15', 'nay', 'D'), (2, '12', 'aye', 'R'), (2, '14', 'aye', 'R'),
    (3, '11', 'aye', 'D'), (3, '13', 'nay', 'D'), (3, '15', 'not_voting', 'D'), (3, '12', 'aye', 'R'), (3, '14', 'nay', 'R'),
    (4, '11', 'nay', 'D'), (4, '13', 'nay', 'D'), (4, '15', 'aye', 'D'), (4, '12', 'nay', 'R'), (4, '14', 'aye', 'R')
  ) as c(v, p, pos, party);
