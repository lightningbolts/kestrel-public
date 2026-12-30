-- K-440 (decision 0498): additions to the K-430 sample (test/k430-sample.sql) for the reads K-440
-- speeds: members' role histories (the directory's start of service), former members, bill
-- subjects (the subject menu's live count), districts, the stored bill counts, and stale stored
-- bill menus. Run once, after k430-sample.sql, on the same scratch database, then the members job,
-- which writes each member's activity row and voting records (ml.member_activity, decision 0278;
-- ml.member_session_votes):
--   psql postgres://kestrel:kestrel@localhost:5432/kestrel_k430_perf -f apps/web/test/k440-sample.sql
--   (cd services/ml && KESTREL_DB_NAME=kestrel_k430_perf uv run python -m kestrel_ml.members --all-votes)
-- Values come from hashes of the row numbers, so every run builds the same sample.
\set ON_ERROR_STOP on
set client_min_messages = warning;
set synchronous_commit = off;

-- Each current member (from 2023) also served before: up to 15 two-year terms in Congress, up to 7
-- in a state, ending the day the current seat began. Every third term starts a new role (a party
-- or district change), so a member's service is several roles that meet, and one member in five
-- has a two-year break before their last earlier role.
insert into core.person_roles (person_id, chamber_id, party, start_date, end_date)
select r.person_id, r.chamber_id, r.party,
       make_date(2023 - 2 * least(t.terms, (k + 1) * 3), 1, 1) - case when b.gap and k > 0 then 730 else 0 end,
       make_date(2023 - 2 * k * 3, 1, 1) - case when b.gap and k > 0 then 730 else 0 end
  from core.person_roles r
  join core.chambers ch on ch.id = r.chamber_id
  cross join lateral (select 1 + abs(hashtext('terms' || r.person_id::text)) % case when ch.jurisdiction_id = 'k430-us' then 15 else 7 end as terms) t
  cross join lateral (select abs(hashtext('gap' || r.person_id::text)) % 5 = 0 as gap) b
  cross join lateral generate_series(0, (t.terms - 1) / 3) k
 where r.chamber_id like 'k430-%' and r.start_date = date '2023-01-01'
   and make_date(2023 - 2 * k * 3, 1, 1) > make_date(2023 - 2 * least(t.terms, (k + 1) * 3), 1, 1);

-- Former members with no seat since 2019: 12,000 in Congress (from 1789) and 200 for each state
-- chamber, each with one to four roles of up to three terms.
create temp table k440_former as
select ch.id as chamber_id, n, uuid_v7() as person_id,
       case when n % 2 = 0 then 'Republican' else 'Democratic' end as party,
       case when ch.jurisdiction_id = 'k430-us' then 1789 + (n * 7) % 228 else 1960 + (n * 7) % 57 end as first_year
  from core.chambers ch
  cross join lateral generate_series(1, case when ch.jurisdiction_id = 'k430-us' then 6000 else 200 end) n
 where ch.id like 'k430-%' and ch.kind <> 'joint';
insert into core.people (id, full_name, sort_name)
select person_id, 'Former ' || chamber_id || ' ' || n, 'former-' || chamber_id || lpad(n::text, 5, '0') from k440_former;
insert into core.person_roles (person_id, chamber_id, party, start_date, end_date)
select f.person_id, f.chamber_id, f.party, make_date(f.first_year + 6 * k, 1, 1), make_date(least(f.first_year + 6 * k + 6, 2019), 1, 1)
  from k440_former f
  cross join lateral generate_series(0, abs(hashtext('roles' || f.person_id::text)) % 4) k
 where f.first_year + 6 * k < 2018;

-- Subjects: two to six of 400 for a state bill, five to twenty for a bill in Congress.
update core.bills b
   set subjects = array(select 'Subject ' || lpad((abs(hashtext(b.id::text || k)) % 400)::text, 3, '0')
                          from generate_series(1, case when b.jurisdiction_id = 'k430-us' then 5 + abs(hashtext('n' || b.id::text)) % 16
                                                       else 2 + abs(hashtext('n' || b.id::text)) % 5 end) k)
 where b.jurisdiction_id like 'k430-%';

-- The stored bill counts (ml.bill_counts), as kestrel_ml.dashboards writes them.
insert into ml.bill_counts (session_id, jurisdiction_id, bills, bill_types, counted_at)
select session_id, jurisdiction_id, count(*)::int, '{bill}', now()
  from core.bills where jurisdiction_id like 'k430-%' and removed_at is null group by 1, 2
on conflict do nothing;

-- Districts: one for each seat in each of two maps (2012 and 2022), with a polygon of 200 points,
-- and every role placed in the district its seat number names (the 2022 map from 2023).
insert into core.districts (chamber_id, plan_year, valid_from, valid_to, code, name, geom, centroid)
select ch.id, py, make_date(py, 1, 1), case when py = 2012 then date '2022-12-31' end, seat::text,
       ch.name || ' District ' || seat,
       st_multi(st_buffer(st_makepoint(-120 + (seat % 50) * 0.5, 30 + (seat / 50) * 0.5)::geometry, 0.2, 50))::geography,
       st_makepoint(-120 + (seat % 50) * 0.5, 30 + (seat / 50) * 0.5)::geography
  from core.chambers ch
  cross join generate_series(1, coalesce(ch.seats, 0)) seat
  cross join (values (2012), (2022)) p(py)
 where ch.id like 'k430-%' and ch.kind <> 'joint';
update core.person_roles r
   set district_id = d.id
  from core.people p, core.districts d
 where p.id = r.person_id and r.chamber_id like 'k430-%'
   and d.chamber_id = r.chamber_id
   and d.plan_year = case when r.start_date >= date '2023-01-01' then 2022 else 2012 end
   and d.code = (1 + abs(hashtext(p.sort_name)) % (select ch.seats from core.chambers ch where ch.id = r.chamber_id))::text;

-- Stored bill menus (ml.bill_menus) counted for each legislature's previous session, as after a
-- new session begins and before kestrel_ml.dashboards counts it: the subject menu is then counted
-- live (lib/data/bill-filters.ts filterMenus).
insert into ml.bill_menus (jurisdiction_id, session_id, subjects, sponsors, counted_at)
select s.jurisdiction_id, s.id, '[]', '[]', now() from core.sessions s
 where s.jurisdiction_id like 'k430-%'
   and s.start_date = (select max(x.start_date) - interval '2 years' from core.sessions x where x.jurisdiction_id = s.jurisdiction_id)
on conflict do nothing;

vacuum analyze;
