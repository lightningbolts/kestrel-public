-- K-430 (decision 0500): a production-sized local sample for the web app's slowest reads.
-- Run on an empty, migrated scratch database, never on the test template or production:
--   KESTREL_DB_NAME=kestrel_k430_perf make migrate
--   psql postgres://kestrel:kestrel@localhost:5432/kestrel_k430_perf -f apps/web/test/k430-sample.sql
-- Sizes: 52 legislatures, 506,000 bills, 3,036,000 bill actions, about 150,000 votes with about
-- 8.5 million casts, 200,000 ingest runs, 150,000 hearings with 600,000 agenda items. Values come
-- from hashes of the row numbers, so every run builds the same sample.
\set ON_ERROR_STOP on
set client_min_messages = warning;
set synchronous_commit = off;

create temp table k430_j (abbr text primary key, tz text, bills int, lower_seats int, upper_seats int,
                          floor_votes int, kind text);
insert into k430_j
select abbr, case when abbr in ('ca', 'wa', 'or', 'nv') then 'America/Los_Angeles' else 'America/New_York' end,
       case abbr when 'us' then 60000 when 'ny' then 60000 when 'tx' then 30000 when 'ca' then 24000 else 6917 end,
       case abbr when 'us' then 435 when 'ca' then 80 when 'ny' then 150 when 'ne' then 49 else 100 end,
       case abbr when 'us' then 100 when 'ca' then 40 when 'ny' then 63 when 'ne' then 0 else 40 end,
       case abbr when 'us' then 8000 when 'ca' then 5000 when 'ny' then 3000 else 500 end,
       case abbr when 'us' then 'federal' when 'dc' then 'district' else 'state' end
  from unnest(string_to_array(
    'us,al,ak,az,ar,ca,co,ct,de,dc,fl,ga,hi,id,il,in,ia,ks,ky,la,me,md,ma,mi,mn,ms,mo,mt,ne,nv,nh,nj,nm,ny,nc,nd,oh,ok,or,pa,ri,sc,sd,tn,tx,ut,vt,va,wa,wv,wi,wy',
    ',')) abbr;

insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
select 'k430-' || abbr, kind, upper(abbr), abbr, tz, upper(abbr) || ' Legislature' from k430_j;

insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats)
select 'k430-' || abbr || '-lower', 'k430-' || abbr, case when upper_seats = 0 then 'unicameral' else 'lower' end,
       case when abbr = 'us' then 'House of Representatives' else 'House' end, 'Representative', lower_seats
  from k430_j
union all
select 'k430-' || abbr || '-upper', 'k430-' || abbr, 'upper', 'Senate', 'Senator', upper_seats from k430_j where upper_seats > 0
union all
select 'k430-' || abbr || '-joint', 'k430-' || abbr, 'joint', 'Joint', 'Member', null from k430_j;

-- Four two-year sessions, 2019-2020 to 2025-2026 (Congresses 116 to 119).
insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date, end_date)
select 'k430-' || abbr,
       case when abbr = 'us' then (116 + k)::text else (2019 + 2 * k) || '-' || (2020 + 2 * k) end,
       case when abbr = 'us' then (116 + k) || 'th Congress' else (2019 + 2 * k) || '-' || (2020 + 2 * k) || ' Regular Session' end,
       case when abbr = 'us' then 'congress' else 'biennium' end, true,
       make_date(2019 + 2 * k, 1, 1), make_date(2020 + 2 * k, 12, 31)
  from k430_j cross join generate_series(0, 3) k;

create temp table k430_s as
select s.id, s.jurisdiction_id, j.abbr, s.start_date, row_number() over (partition by s.jurisdiction_id order by s.start_date) - 1 as k
  from core.sessions s join k430_j j on 'k430-' || j.abbr = s.jurisdiction_id;

-- 200,000 runs over the last 90 days: one Open States run per state at a time, and the federal adapters.
insert into ingest.runs (adapter, jurisdiction_id, kind, status, started_at, finished_at, code_version)
select case when n % 10 = 0 then 'us-votes' when n % 10 = 1 then 'govinfo-billstatus' else 'openstates' end,
       case when n % 10 in (0, 1) then null
            else 'k430-' || (array(select abbr from k430_j where abbr <> 'us' order by abbr))[1 + (n / 10) % 51] end,
       'live', case when n % 23 = 0 then 'failed' else 'succeeded' end,
       timestamptz '2026-12-03 00:00Z' - (200000 - n) * interval '38.88 seconds',
       timestamptz '2026-12-03 00:00Z' - (200000 - n) * interval '38.88 seconds' + interval '30 seconds',
       'k430'
  from generate_series(1, 200000) n;
create temp table k430_runs as
select (array_agg(id order by id desc))[1:50] as ids, coalesce(jurisdiction_id, 'k430-us') as jurisdiction_id
  from ingest.runs where code_version = 'k430' and status = 'succeeded' group by 2;

-- 506,000 bills, a quarter in each session, the newest session's actions up to 2026-12-02.
insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title,
                        stage, introduced_on, last_action_on, content_hash, changed_at, last_run_id)
select 'k430-' || j.abbr, s.id, 'k430-' || j.abbr || case when n % 2 = 0 then '-lower' else case when j.upper_seats = 0 then '-lower' else '-upper' end end,
       case when n % 2 = 0 then 'HB' else 'SB' end, 1000 + n / 4, case when n % 2 = 0 then 'HB ' else 'SB ' end || (1000 + n / 4),
       'An act relating to ' || (array['water', 'schools', 'taxes', 'health care', 'roads', 'elections', 'housing', 'energy'])[1 + n % 8]
         || ' and ' || (array['counties', 'cities', 'courts', 'agencies', 'workers', 'families'])[1 + (n / 8) % 6] || ' number ' || n,
       (array['introduced', 'in_committee', 'passed_committee', 'passed_origin', 'passed_both', 'enacted', 'dead'])[1 + abs(hashtext('st' || n)) % 7],
       s.start_date + abs(hashtext('in' || j.abbr || n)) % 400,
       least(s.start_date + abs(hashtext('in' || j.abbr || n)) % 400 + abs(hashtext('la' || j.abbr || n)) % 330, date '2026-12-02'),
       sha256(('k430' || j.abbr || n)::bytea), now(), r.ids[1 + n % 50]
  from k430_j j
  cross join generate_series(0, j.bills - 1) n
  join k430_s s on s.jurisdiction_id = 'k430-' || j.abbr and s.k = n % 4
  join k430_runs r on r.jurisdiction_id = 'k430-' || j.abbr;

-- Six actions a bill, from its introduction to its last action.
insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, actor, description, action_hash, last_run_id)
select b.id, k, b.introduced_on + ((b.last_action_on - b.introduced_on) * k) / 5, b.origin_chamber_id,
       case when k in (1, 2) then 'committee' else 'chamber' end,
       (array['First reading', 'Referred to committee', 'Public hearing', 'Passed committee', 'Second reading', 'Third reading, passed'])[k + 1],
       sha256((b.id::text || k)::bytea), b.last_run_id
  from core.bills b cross join generate_series(0, 5) k
 where b.jurisdiction_id like 'k430-%';

-- Members: a current one (from 2023) and a former one (2019 to 2023) for each seat.
create temp table k430_seat as
select ch.id as chamber_id, ch.jurisdiction_id, seat, era, uuid_v7() as person_id,
       case when seat % 2 = 0 then 'Republican' else 'Democratic' end as party
  from core.chambers ch cross join generate_series(1, coalesce(ch.seats, 0)) seat cross join (values (0), (1)) e(era)
 where ch.id like 'k430-%';
insert into core.people (id, full_name, sort_name)
select person_id, 'Member ' || chamber_id || ' ' || seat || ' ' || era, chamber_id || lpad(seat::text, 4, '0') || era from k430_seat;
insert into core.person_roles (person_id, chamber_id, party, start_date, end_date)
select person_id, chamber_id, party, case era when 0 then date '2019-01-01' else date '2023-01-01' end,
       case era when 0 then date '2023-01-01' end
  from k430_seat;

-- Floor roll calls (and one committee roll call for every two), 2019 to 2026-12-02, three on each
-- bill, so members change sides on some bills.
insert into core.committees (jurisdiction_id, chamber_id, name)
select jurisdiction_id, id, 'Committee on ' || name from core.chambers where id like 'k430-%' and kind <> 'joint';
create temp table k430_cm as select id, chamber_id from core.committees where jurisdiction_id like 'k430-%';
create temp table k430_b as
select id, session_id, origin_chamber_id, row_number() over (partition by session_id, origin_chamber_id order by base_number, bill_type) as rn,
       count(*) over (partition by session_id, origin_chamber_id) as cnt
  from core.bills where jurisdiction_id like 'k430-%';
create index on k430_b (session_id, origin_chamber_id, rn);
analyze k430_b;

insert into core.votes (session_id, chamber_id, bill_id, committee_id, voted_on, voted_at, motion, motion_kind, direction,
                        threshold, record_kind, result, source_key, last_run_id)
select s.id, ch.id,
       (select b.id from k430_b b where b.session_id = s.id and b.origin_chamber_id = ch.id
         and b.rn = 1 + (n / 3) % 800),
       case when n % 3 = 2 then cm.id end,
       d, d + interval '9 hours' + (n % 300) * interval '1 minute',
       'Motion ' || n, case when n % 3 = 0 then 'passage' else 'amendment' end, 1, 'majority_elected',
       'roll_call', case when n % 7 = 0 then 'fail' else 'pass' end, 'k430-' || ch.id || '-' || n,
       r.ids[1 + n % 50]
  from core.chambers ch
  join k430_j j on 'k430-' || j.abbr = ch.jurisdiction_id
  join k430_cm cm on cm.chamber_id = ch.id
  join k430_runs r on r.jurisdiction_id = ch.jurisdiction_id
  cross join generate_series(0, j.floor_votes * 3 / 2 - 1) n
  cross join lateral (select date '2019-01-15' + ((date '2026-12-02' - date '2019-01-15') * n::bigint / (j.floor_votes * 3 / 2))::int as d) dd
  join k430_s s on s.jurisdiction_id = ch.jurisdiction_id and dd.d >= s.start_date and dd.d < (s.start_date + interval '2 years')::date
 where ch.kind <> 'joint';

-- A cast for every seat on a floor roll call, ten on a committee roll call.
insert into core.vote_casts (vote_id, person_id, name_raw, position, party_at_vote, district_at_vote)
select v.id, st.person_id, 'Member ' || st.seat,
       case when abs(hashtext(v.id::text || st.seat)) % 100 < 60 then 'aye'
            when abs(hashtext(v.id::text || st.seat)) % 100 < 94 then 'nay' else 'excused' end,
       st.party, st.seat::text
  from core.votes v
  join k430_seat st on st.chamber_id = v.chamber_id and st.era = case when v.voted_on >= date '2023-01-01' then 1 else 0 end
 where v.source_key like 'k430-%' and (v.committee_id is null or st.seat <= 10);

-- 150,000 hearings, 2019 to January 2027, four agenda items each.
insert into core.hearings (jurisdiction_id, chamber_id, committee_id, starts_at, source_key, content_hash, last_run_id)
select cm.jurisdiction_id, cm.chamber_id, cm.id,
       timestamptz '2019-01-10 17:00Z' + ((timestamptz '2027-01-31' - timestamptz '2019-01-10 17:00Z') * n::float8 / 1470),
       'k430-h-' || cm.id || '-' || n, sha256(('h' || cm.id || n)::bytea), r.ids[1 + n % 50]
  from core.committees cm
  join k430_runs r on r.jurisdiction_id = cm.jurisdiction_id
  cross join generate_series(0, 1469) n
 where cm.jurisdiction_id like 'k430-%';
insert into core.hearing_items (hearing_id, ordinal, bill_id, item_kind)
select h.id, k, (select b.id from core.bills b where b.jurisdiction_id = h.jurisdiction_id and b.bill_type = 'HB' and b.base_number = 1000 + (abs(hashtext(h.id::text || k)) % 1700) limit 1),
       case when k % 2 = 0 then 'public_hearing' else 'executive_action' end
  from core.hearings h cross join generate_series(1, 4) k
 where h.source_key like 'k430-h-%';

vacuum analyze;
