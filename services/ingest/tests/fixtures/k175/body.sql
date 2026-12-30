-- The per-jurisdiction rows of the K-175 fixture; all_jurisdictions.py loads the chambers first.
-- Sessions: one per jurisdiction, in progress on the test day.
insert into core.sessions (id, jurisdiction_id, identifier, name, kind, bill_numbering, start_date, end_date)
select md5('k175|session|' || j.id)::uuid, j.id,
       case when j.kind = 'federal' then '119' else '2025-2026' end,
       case when j.kind = 'federal' then '119th Congress' else '2025-2026 Regular Session' end,
       case when j.kind = 'federal' then 'congress' else 'biennium' end, true,
       case when j.kind = 'federal' then date '2025-01-03' else date '2025-01-01' end,
       case when j.kind = 'federal' then date '2027-01-03' else date '2026-12-31' end
  from (select distinct jid as id, (select kind from core.jurisdictions where id = fx.jid) as kind from fx) j
on conflict (jurisdiction_id, identifier) do nothing;

-- Members: one per seat, numbered within the chamber (and state, for Congress).
create temp table fxm as
select fx.*, n, md5('k175|person|' || fx.chamber_id || '|' || coalesce(fx.st, '') || '|' || n)::uuid as person_id,
       case when n % 2 = 1 then 'Democratic' else 'Republican' end as party
  from fx cross join lateral generate_series(1, fx.members) as n;

insert into core.people (id, full_name, sort_name, last_run_id)
select person_id, 'Member ' || upper(coalesce(st, abbr)) || ' ' || chamber_id || ' ' || n,
       chamber_id || ' ' || coalesce(st, '') || ' ' || lpad(n::text, 4, '0'), 17501
  from fxm;

-- Districts: one per chamber holding every seat, and one at-large U.S. House district per state.
insert into core.districts (id, chamber_id, plan_year, valid_from, code, name, seats, population_estimate, geom, centroid)
select md5('k175|district|' || chamber_id || '|' || coalesce(st, ''))::uuid, chamber_id, 2022, '2022-01-01',
       case when st is null then '1' else upper(st) || '-AL' end,
       case when st is null then 'District 1' else upper(st) || ' at large' end,
       members, members * 50000,
       ST_GeogFromText(format('MULTIPOLYGON(((%s 30,%s 30,%s 31,%s 31,%s 30)))', x, x + 1, x + 1, x, x)),
       ST_GeogFromText(format('POINT(%s 30.5)', x + 0.5))
  from (select fx.*, -120 + row_number() over (order by chamber_id, st) * 0.01 as x from fx) d
 where chamber_id <> 'us-upper';

insert into core.person_roles (person_id, chamber_id, district_id, seat_label, party, start_date)
select person_id, chamber_id,
       case when chamber_id <> 'us-upper'
            then md5('k175|district|' || chamber_id || '|' || coalesce(st, ''))::uuid end,
       case when chamber_id = 'us-upper' then upper(st) || ', Class ' || n end,
       party, '2025-01-01'
  from fxm;

-- Bills: 25 per chamber (Congress: per chamber, sponsored across the states).
create temp table fxc as select distinct abbr, jid, chamber_id from fx;
insert into core.bills (id, jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title,
                        stage, introduced_on, last_action_on, content_hash, changed_at, last_run_id)
select md5('k175|bill|' || c.chamber_id || '|' || n)::uuid, c.jid, md5('k175|session|' || c.jid)::uuid, c.chamber_id,
       case when c.chamber_id like '%-upper' then 'SB' else 'HB' end, 1000 + n,
       case when c.chamber_id like '%-upper' then 'SB ' else 'HB ' end || (1000 + n),
       -- Every bill is on schools (the topic that rose, with 25 bills behind it), and one more topic.
       'Concerning school funding and ' || (array['health insurance', 'property tax', 'water quality',
                                                   'business licensing', 'child care'])[n % 5 + 1] || ' ' || n,
       case when n <= 5 then 'enacted' when n <= 10 then 'passed_origin' else 'in_committee' end,
       date '2025-01-15' + n, date '2026-11-18', '\x00', now(), 17501
  from fxc c cross join generate_series(1, 25) as n;

insert into core.bill_versions (bill_id, source_version_key, version_label, version_date, ordinal, url, text_sha256, text_object_key)
select b.id, 'v1', 'Original', b.introduced_on, 1, 'https://example.test/' || b.id, '\x01', 'text/' || b.id
  from core.bills b where b.last_run_id = 17501;

insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, actor, description, classification, action_hash, last_run_id)
select b.id, k, case k when 1 then b.introduced_on when 2 then b.introduced_on + 1 else date '2026-11-18' end,
       b.origin_chamber_id, case k when 2 then 'committee' else 'chamber' end,
       case k when 1 then 'First reading.' when 2 then 'Referred to Appropriations.' else 'Third reading, passed.' end,
       case k when 1 then '{introduction}'::text[] when 2 then '{referral-committee}'::text[] else '{passage}'::text[] end,
       sha256(convert_to(b.id::text || k, 'UTF8')), 17501
  from core.bills b cross join generate_series(1, 3) as k where b.last_run_id = 17501;

update core.bills b set enacted_on = date '2026-06-01', executive_action = 'signed'
 where b.last_run_id = 17501 and b.stage = 'enacted';

insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal)
select b.id, m.person_id, 'Member', 'primary', 1
  from core.bills b
  join lateral (select person_id from fxm where fxm.chamber_id = b.origin_chamber_id
                 order by st nulls first, n offset (b.base_number % 3) limit 1) m on true
 where b.last_run_id = 17501;
insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal)
select b.id, m.person_id, 'Member', 'cosponsor', 2
  from core.bills b
  join lateral (select person_id from fxm where fxm.chamber_id = b.origin_chamber_id
                 order by st nulls first, n offset (b.base_number % 3) + 1 limit 1) m on true
 where b.last_run_id = 17501;

-- One floor roll call per chamber on its first bill; every member votes, every cast is linked.
insert into core.votes (id, session_id, chamber_id, bill_id, voted_on, motion, motion_kind, direction, threshold,
                        record_kind, result, reported_counts, counts_match, source_key, last_run_id)
select md5('k175|vote|' || c.chamber_id)::uuid, md5('k175|session|' || c.jid)::uuid, c.chamber_id,
       md5('k175|bill|' || c.chamber_id || '|1')::uuid, date '2026-11-18', 'Final passage', 'passage', 1,
       'majority_voting', 'roll_call', 'pass', '{}', true, 'k175/vote/' || c.chamber_id, 17501
  from fxc c;
insert into core.vote_casts (vote_id, person_id, name_raw, position, party_at_vote)
select md5('k175|vote|' || chamber_id)::uuid, person_id, 'Member',
       case when n % 5 = 0 then 'nay' else 'aye' end, party
  from fxm;

-- One committee per chamber with three members.
insert into core.committees (id, jurisdiction_id, chamber_id, name, kind, source_key)
select md5('k175|committee|' || chamber_id)::uuid, jid, chamber_id, 'Appropriations', 'fiscal', 'k175/' || chamber_id
  from fxc;
insert into core.committee_members (committee_id, person_id, session_id, role)
select md5('k175|committee|' || m.chamber_id)::uuid, m.person_id, md5('k175|session|' || m.jid)::uuid,
       case when m.n = 1 then 'chair' else 'member' end
  from (select fxm.*, row_number() over (partition by chamber_id order by st nulls first, n) as k from fxm) m
 where m.k <= 3;

update core.bill_actions a set committee_id = md5('k175|committee|' || a.chamber_id)::uuid
 where a.last_run_id = 17501 and a.ordinal = 2;

-- The session before, so the topics panel has a share change: its bills are all on farms.
insert into core.sessions (id, jurisdiction_id, identifier, name, kind, bill_numbering, start_date, end_date)
select md5('k175|prior|' || jid)::uuid, jid,
       case when chamber_id like 'us-%' then '118' else '2023-2024' end,
       case when chamber_id like 'us-%' then '118th Congress' else '2023-2024 Regular Session' end,
       case when chamber_id like 'us-%' then 'congress' else 'biennium' end, true,
       case when chamber_id like 'us-%' then date '2023-01-03' else date '2023-01-01' end,
       case when chamber_id like 'us-%' then date '2025-01-03' else date '2024-12-31' end
  from (select distinct on (jid) jid, chamber_id from fxc order by jid, chamber_id) c
on conflict (jurisdiction_id, identifier) do nothing;
insert into core.bills (id, jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title,
                        stage, introduced_on, last_action_on, content_hash, changed_at, last_run_id)
select md5('k175|prior-bill|' || c.chamber_id || '|' || n)::uuid, c.jid, md5('k175|prior|' || c.jid)::uuid,
       c.chamber_id, case when c.chamber_id like '%-upper' then 'SB' else 'HB' end, 1000 + n,
       case when c.chamber_id like '%-upper' then 'SB ' else 'HB ' end || (1000 + n), 'Concerning farm labor ' || n, 'in_committee',
       date '2023-01-15' + n, date '2023-03-01', '\x00', now(), 17501
  from fxc c cross join generate_series(1, 10) as n;
