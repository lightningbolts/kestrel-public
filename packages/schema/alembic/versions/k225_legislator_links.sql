-- Alembic revision k225_legislator_links: every row that names a legislator is tied to the
-- stored roles (K-225, docs/decisions/0306-one-legislator-matcher.md). Vote and bill adapters
-- write these tables all day, so wait for their transactions (decision 0063). The new column
-- has a constant default (no table rewrite); each index reads its table once.
set local lock_timeout = '15min';
set local statement_timeout = '20min';

-- A sponsor that is not a person: a committee (linked through committee_id when one matched)
-- or an office ('GOVERNOR'), so it is not counted as a missing person.
alter table core.bill_sponsors
  add column entity text not null default 'person' check (entity in ('person', 'committee', 'office'));

-- Sponsors with no person and no committee yet: what the matcher still has to read.
create index bill_sponsors_unlinked on core.bill_sponsors (bill_id)
  where person_id is null and committee_id is null and entity = 'person';
-- Casts with no person yet, by vote: a roster change relinks only these.
create index vote_casts_unlinked on core.vote_casts (vote_id) where person_id is null;
-- Linked casts with no party, by vote: the read fallback of core.vote_cast_flags reads these.
create index vote_casts_vote_no_party on core.vote_casts (vote_id)
  where person_id is not null and party_at_vote is null;
-- A person's roles in one chamber by start: the role on a vote's date.
create index person_roles_person_chamber on core.person_roles (person_id, chamber_id, start_date);

-- A cast that has a person takes party and district from the person's role when it is
-- written, whichever writer links it: the role covering the vote date, else the nearest one in
-- the chamber, as commit.fill_cast_roles picks it (decision 0053). A stored value stays.
create function core.cast_role_fill() returns trigger
  language plpgsql
  set search_path = pg_catalog
as $$
declare
  role_party text;
  role_code text;
begin
  select pr.party, d.code into role_party, role_code
    from core.votes v
    join core.person_roles pr on pr.person_id = new.person_id and pr.chamber_id = v.chamber_id
    left join core.districts d on d.id = pr.district_id
   where v.id = new.vote_id
   order by (v.voted_on >= pr.start_date and (pr.end_date is null or v.voted_on < pr.end_date)) desc,
            abs(v.voted_on - pr.start_date)
   limit 1;
  new.party_at_vote := coalesce(new.party_at_vote, role_party);
  new.district_at_vote := coalesce(new.district_at_vote, role_code);
  return new;
end
$$;
create trigger vote_casts_role before insert or update of person_id on core.vote_casts
  for each row when (new.person_id is not null and (new.party_at_vote is null or new.district_at_vote is null))
  execute function core.cast_role_fill();

-- Every cast with the party and district it had: the stored copy, else the person's role in
-- the vote's chamber on the vote date. No page depends on a fill job having run. The role join
-- applies only to a linked cast missing a copy.
create view core.cast_roles as
select x.id as cast_id,
       x.vote_id,
       x.person_id,
       x.name_raw,
       x.position,
       coalesce(x.party_at_vote, r.party) as party,
       coalesce(x.district_at_vote, d.code) as district
  from core.vote_casts x
  join core.votes v on v.id = x.vote_id
  -- The exclusion constraint on person_roles allows one role per person, chamber, and date,
  -- so this join adds no rows.
  left join core.person_roles r on (x.party_at_vote is null or x.district_at_vote is null)
                               and r.person_id = x.person_id and r.chamber_id = v.chamber_id
                               and r.start_date <= v.voted_on
                               and (r.end_date is null or r.end_date > v.voted_on)
  left join core.districts d on d.id = r.district_id;
-- Default privileges already grant these; granting again in schema.sql's order keeps the
-- privilege lists identical, so the drift check compares equal (as k15_votes does).
revoke all on core.cast_roles from kestrel_normalizer, kestrel_ingest, kestrel_ml, kestrel_web;
grant select, insert, update, delete on core.cast_roles to kestrel_normalizer;
grant select on core.cast_roles to kestrel_ingest, kestrel_ml, kestrel_web;

create or replace view core.vote_party_majorities as
select x.vote_id,
       x.party,
       count(*) filter (where x.position = 'aye')::int as aye,
       count(*) filter (where x.position = 'nay')::int as nay,
       case when count(*) filter (where x.position = 'aye') > count(*) filter (where x.position = 'nay') then 'aye'
            when count(*) filter (where x.position = 'nay') > count(*) filter (where x.position = 'aye') then 'nay'
       end as majority
  from core.cast_roles x
  join core.votes v on v.id = x.vote_id
 where v.record_kind = 'roll_call'
   and x.party is not null
   and x.party !~* '^(independent|nonpartisan|no party)'
 group by x.vote_id, x.party;

create or replace view core.vote_cast_flags as
select x.cast_id,
       x.vote_id,
       v.bill_id,
       v.session_id,
       v.chamber_id,
       v.voted_on,
       x.person_id,
       x.position,
       x.party as party_at_vote,
       x.district as district_at_vote,
       case when v.direction is null then null
            when x.position = 'aye' then v.direction::int
            when x.position = 'nay' then -v.direction::int
       end as lean,
       pm.majority as party_majority,
       (x.position in ('aye', 'nay') and pm.majority is not null and x.position <> pm.majority) as broke_with_party
  from core.cast_roles x
  join core.votes v on v.id = x.vote_id
  left join lateral (
    -- The vote_party_majorities rule, read for this cast's own vote and party only, so a filter
    -- on a person or a session never groups every roll call (decision 0062). Casts with a
    -- stored party come from vote_casts_party; the few without one take their role's party.
    -- It reads only the cast's vote and party, so the planner caches it per vote and party.
    select case when count(*) filter (where y.position = 'aye') > count(*) filter (where y.position = 'nay') then 'aye'
                when count(*) filter (where y.position = 'nay') > count(*) filter (where y.position = 'aye') then 'nay'
           end as majority
      from (select s.position from core.vote_casts s
             where s.vote_id = x.vote_id and s.party_at_vote = x.party
            union all
            select u.position from core.vote_casts u
              join core.votes w on w.id = u.vote_id
              join core.person_roles ur on ur.person_id = u.person_id and ur.chamber_id = w.chamber_id
                                       and ur.start_date <= w.voted_on
                                       and (ur.end_date is null or ur.end_date > w.voted_on)
             where u.vote_id = x.vote_id and u.person_id is not null and u.party_at_vote is null
               and ur.party = x.party) y
     where x.party !~* '^(independent|nonpartisan|no party)') pm on true
 where v.record_kind = 'roll_call' and v.removed_at is null;

create or replace view core.vote_split_districts as
select x.vote_id, x.district,
       count(*)::int as members,
       count(*) filter (where x.position = 'aye')::int as aye,
       count(*) filter (where x.position = 'nay')::int as nay
  from core.cast_roles x
  join core.votes v on v.id = x.vote_id
 where v.record_kind = 'roll_call' and v.removed_at is null and x.district is not null
 group by x.vote_id, x.district
having count(*) > 1
   and count(*) filter (where x.position = 'aye') > 0
   and count(*) filter (where x.position = 'nay') > 0;
