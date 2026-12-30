-- K-437 (decision 0495): the workspace layout's and the people feed's data on a production-sized
-- local sample. Run on a scratch database after K-430's sample (apps/web/test/k430-sample.sql),
-- never on the test template or production:
--   KESTREL_DB_NAME=kestrel_k437_perf make migrate
--   psql postgres://kestrel:kestrel@localhost:5432/kestrel_k437_perf -f apps/web/test/k430-sample.sql
--   psql postgres://kestrel:kestrel@localhost:5432/kestrel_k437_perf -f apps/web/test/k437-sample.sql
-- Adds: a primary sponsor and two cosponsors on every bill (about 1.5 million sponsor rows), the
-- live events of 2025-12-01 to 2026-12-02 (an action.added event for every action, a
-- stage.changed event for every third, bill.introduced, sponsor.changed for late cosponsors, and
-- vote.recorded for every roll call, one in ten through a retired copy it replaced, decision
-- 0095), and one workspace shaped like production's "click-platforms": 30 tracked bills, 2
-- clients, 1 list, 10 followed legislators with thousands of casts each. Deterministic.
\set ON_ERROR_STOP on
set client_min_messages = warning;
set synchronous_commit = off;
begin;

create temp table k437_seat as
select p.id as person_id, r.chamber_id, r.start_date, coalesce(r.end_date, date '2099-01-01') as end_date,
       row_number() over (partition by r.chamber_id, r.start_date order by p.sort_name) as seat,
       count(*) over (partition by r.chamber_id, r.start_date) as seats, p.full_name
  from core.person_roles r join core.people p on p.id = r.person_id
 where r.chamber_id like 'k430-%';
create index on k437_seat (chamber_id, seat);
analyze k437_seat;

-- Three sponsors a bill from its origin chamber's members of the time: a primary and two cosponsors.
-- A cosponsor of a bill introduced since 2025-12-01 joined later (dated after the introduction) in
-- one bill of three.
insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal, added_on)
select b.id, st.person_id, st.full_name, case when k = 0 then 'primary' else 'cosponsor' end, k,
       case when k > 0 and b.introduced_on >= date '2025-12-01' and abs(hashtext('late' || b.id::text)) % 3 = 0
            then b.introduced_on + 5 end
  from core.bills b
  cross join generate_series(0, 2) k
  join lateral (select st.person_id, st.full_name from k437_seat st
                 where st.chamber_id = b.origin_chamber_id and b.introduced_on >= st.start_date and b.introduced_on < st.end_date
                   and st.seat = 1 + (abs(hashtext('sp' || b.id::text)) + 7 * k) % st.seats limit 1) st on true
 where b.jurisdiction_id like 'k430-%';

-- A retired copy for one roll call in ten from 2025-12-01 on: the event names the copy.
insert into core.votes (session_id, chamber_id, bill_id, committee_id, voted_on, voted_at, motion, motion_kind, direction,
                        threshold, record_kind, result, source_key, last_run_id, removed_at, replaced_by)
select session_id, chamber_id, bill_id, committee_id, voted_on, voted_at, motion, motion_kind, direction,
       threshold, record_kind, result, 'k437-old-' || source_key, last_run_id, now(), id
  from core.votes
 where source_key like 'k430-%' and voted_on >= date '2025-12-01' and bill_id is not null
   and abs(hashtext(source_key)) % 10 = 0;

create temp table k437_ev (bill_id uuid, type text, dedupe_key text, occurred_on date, detected_at timestamptz,
                           payload jsonb, run_id bigint);
-- Every action of the period, and a stage change for every third.
insert into k437_ev
select a.bill_id, 'action.added', encode(a.action_hash, 'hex'), a.acted_on,
       a.acted_on + interval '20 hours' + (abs(hashtext(a.id::text)) % 300) * interval '1 minute', '{}', b.last_run_id
  from core.bill_actions a join core.bills b on b.id = a.bill_id
 where a.acted_on >= date '2025-12-01' and b.jurisdiction_id like 'k430-%';
insert into k437_ev
select a.bill_id, 'stage.changed', 'stage-' || encode(a.action_hash, 'hex'), a.acted_on,
       a.acted_on + interval '20 hours' + (abs(hashtext(a.id::text)) % 300) * interval '1 minute', '{}', b.last_run_id
  from core.bill_actions a join core.bills b on b.id = a.bill_id
 where a.acted_on >= date '2025-12-01' and b.jurisdiction_id like 'k430-%' and a.ordinal % 3 = 0;
insert into k437_ev
select b.id, 'bill.introduced', 'introduced', b.introduced_on, b.introduced_on + interval '19 hours', '{}', b.last_run_id
  from core.bills b
 where b.introduced_on >= date '2025-12-01' and b.jurisdiction_id like 'k430-%';
-- A late cosponsor arrives in a later run than the introduction.
insert into k437_ev
select sp.bill_id, 'sponsor.changed', 'add:' || sp.name_raw || ':' || sp.kind, sp.added_on,
       sp.added_on + interval '19 hours', jsonb_build_object('change', 'add', 'name', sp.name_raw, 'kind', sp.kind),
       b.last_run_id - 1
  from core.bill_sponsors sp join core.bills b on b.id = sp.bill_id
 where sp.added_on is not null and b.jurisdiction_id like 'k430-%';
insert into k437_ev
select v.bill_id, 'vote.recorded', coalesce(r.source_key, v.source_key), v.voted_on,
       v.voted_on + interval '22 hours', '{}', v.last_run_id
  from core.votes v left join core.votes r on r.replaced_by = v.id
 where v.source_key like 'k430-%' and v.voted_on >= date '2025-12-01' and v.bill_id is not null;

create temp table k437_k as
with k as (
  insert into core.event_keys (bill_id, type, dedupe_key)
  select distinct bill_id, type, dedupe_key from k437_ev
  on conflict do nothing
  returning id, bill_id, type, dedupe_key)
select * from k;
insert into core.bill_events (event_id, bill_id, type, occurred_on, detected_at, payload, run_id)
select distinct on (k.id) k.id, e.bill_id, e.type, e.occurred_on, least(e.detected_at, timestamptz '2026-12-03 06:00Z'),
       e.payload, e.run_id
  from k437_ev e join k437_k k on k.bill_id = e.bill_id and k.type = e.type and k.dedupe_key = e.dedupe_key
 order by k.id, e.detected_at;

-- The workspace: an owner, a second member, 30 tracked bills in 1 list and 2 clients' lists.
insert into app.users (id, auth_user_id, email, name)
values ('00000000-0000-7000-8000-000000437001', 'k437-owner', 'owner@k437.test', 'K437 Owner'),
       ('00000000-0000-7000-8000-000000437002', 'k437-member', 'member@k437.test', 'K437 Member');
insert into app.workspaces (id, slug, name, plan, created_by)
values ('00000000-0000-7000-8000-000000437101', 'k437-platforms', 'K437 Platforms', 'firm', '00000000-0000-7000-8000-000000437001');
insert into app.memberships (user_id, workspace_id, role, joined_at)
values ('00000000-0000-7000-8000-000000437001', '00000000-0000-7000-8000-000000437101', 'owner', '2026-09-01'),
       ('00000000-0000-7000-8000-000000437002', '00000000-0000-7000-8000-000000437101', 'editor', '2026-09-01');
insert into app.clients (id, workspace_id, name)
values ('00000000-0000-7000-8000-000000437201', '00000000-0000-7000-8000-000000437101', 'Client A'),
       ('00000000-0000-7000-8000-000000437202', '00000000-0000-7000-8000-000000437101', 'Client B');
insert into app.watchlists (id, workspace_id, client_id, name, created_by)
values ('00000000-0000-7000-8000-000000437301', '00000000-0000-7000-8000-000000437101', null, 'Main', '00000000-0000-7000-8000-000000437001'),
       ('00000000-0000-7000-8000-000000437302', '00000000-0000-7000-8000-000000437101', '00000000-0000-7000-8000-000000437201', 'Client A bills', '00000000-0000-7000-8000-000000437001');
insert into app.watchlist_items (workspace_id, watchlist_id, bill_id, client_id, added_by, added_at)
select '00000000-0000-7000-8000-000000437101',
       case when n < 20 then '00000000-0000-7000-8000-000000437301'::uuid else '00000000-0000-7000-8000-000000437302'::uuid end,
       b.id, case when n >= 20 then '00000000-0000-7000-8000-000000437201'::uuid end,
       '00000000-0000-7000-8000-000000437001', timestamptz '2026-10-01'
  from (select b.id, row_number() over (order by b.id) - 1 as n
          from core.bills b join core.sessions s on s.id = b.session_id
         where b.jurisdiction_id in ('k430-wa', 'k430-us') and s.start_date = date '2025-01-01'
           and b.last_action_on >= date '2026-10-15'
         order by b.id limit 30) b;
insert into app.bill_views (user_id, workspace_id, bill_id, surface, viewed_at)
select '00000000-0000-7000-8000-000000437001', '00000000-0000-7000-8000-000000437101', i.bill_id, 'workspace',
       timestamptz '2026-11-01' + n * interval '1 hour'
  from app.watchlist_items i cross join generate_series(1, 5) n
 where i.workspace_id = '00000000-0000-7000-8000-000000437101';

-- Ten followed legislators from large chambers: five U.S. House members, three senators, two
-- New York Assembly members, all current, the first with committee roll calls too.
insert into app.follows (workspace_id, person_id, added_by, added_at)
select '00000000-0000-7000-8000-000000437101', person_id, '00000000-0000-7000-8000-000000437001', timestamptz '2026-09-15'
  from k437_seat
 where start_date = date '2023-01-01'
   and ((chamber_id = 'k430-us-lower' and seat in (1, 50, 100, 200, 300))
        or (chamber_id = 'k430-us-upper' and seat in (1, 40, 80))
        or (chamber_id = 'k430-ny-lower' and seat in (1, 120)));
-- The member marked the folder seen the day before; the owner never has, so their floor is the
-- follow date.
insert into app.seen_marks (user_id, workspace_id, kind, target_id, seen_at)
values ('00000000-0000-7000-8000-000000437002', '00000000-0000-7000-8000-000000437101', 'people',
        '00000000-0000-7000-8000-000000437101', '2026-12-02 06:00Z');

-- A second workspace that follows ten former Wyoming House members (2019 to 2023): nothing they
-- did has an event, so its feed walks every event of the three kinds and finds none.
insert into app.users (id, auth_user_id, email, name)
values ('00000000-0000-7000-8000-000000437003', 'k437-quiet', 'quiet@k437.test', 'K437 Quiet');
insert into app.workspaces (id, slug, name, plan, created_by)
values ('00000000-0000-7000-8000-000000437102', 'k437-quiet', 'K437 Quiet', 'team', '00000000-0000-7000-8000-000000437003');
insert into app.memberships (user_id, workspace_id, role, joined_at)
values ('00000000-0000-7000-8000-000000437003', '00000000-0000-7000-8000-000000437102', 'owner', '2026-01-01');
insert into app.follows (workspace_id, person_id, added_by, added_at)
select '00000000-0000-7000-8000-000000437102', p.id, '00000000-0000-7000-8000-000000437003', timestamptz '2026-01-01'
  from core.people p where p.sort_name like 'k430-wy-lower%0' order by p.sort_name limit 10;

commit;
vacuum analyze;
