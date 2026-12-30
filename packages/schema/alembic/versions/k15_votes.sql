-- Alembic revision k15_votes: K-15 votes and chamber views (spec section 15, decision 0012).
-- Copied verbatim into packages/schema/schema.sql: person_source_ids and vote_casts.source_member_id
-- in sections 3 and 6, and the views at the end of section 6.

-- A source's own id for a person, such as the WSLWS MemberId that every Washington roll call
-- carries. The normalizer links casts to people through it.
create table core.person_source_ids (
  source text not null,                          -- 'wa-wslws'
  source_id text not null,                       -- '31526'
  person_id uuid not null references core.people on delete cascade,
  primary key (source, source_id)
);
create index person_source_ids_person on core.person_source_ids (person_id);

-- The member id the source printed with the cast, kept so a cast stored before its person can
-- be linked later.
alter table core.vote_casts add column source_member_id text;

-- Derived values (section 15). Plain views, so they are always current when casts change.

-- One row per vote: counts by position from the casts, the ayes needed, and whether the casts
-- add up to the counts the source reported.
create view core.vote_tallies as
select v.id as vote_id,
       v.bill_id,
       v.session_id,
       v.chamber_id,
       v.committee_id,
       v.record_kind,
       v.threshold,
       ch.seats,
       coalesce(c.aye, 0) as aye,
       coalesce(c.nay, 0) as nay,
       coalesce(c.other, 0) as not_voting,
       coalesce(c.signatures, 0) as signatures,
       coalesce(c.total, 0) as casts,
       cm.members as committee_members,
       case v.threshold
         when 'majority_elected' then ch.seats / 2 + 1
         when 'majority_voting' then (coalesce(c.aye, 0) + coalesce(c.nay, 0)) / 2 + 1
         when 'majority_committee' then coalesce(cm.members, c.total) / 2 + 1
         when 'two_thirds_elected' then ceil(2 * ch.seats / 3.0)::int
         when 'two_thirds_present' then ceil(2 * (coalesce(c.aye, 0) + coalesce(c.nay, 0)) / 3.0)::int
         when 'three_fifths_elected' then ceil(3 * ch.seats / 5.0)::int
         when 'sixty_percent_voting' then ceil(0.6 * (coalesce(c.aye, 0) + coalesce(c.nay, 0)))::int
       end as needed,
       case when v.reported_counts = '{}'::jsonb then null
            else not exists (
              select from jsonb_each_text(v.reported_counts) r
               where r.value::int <> (select count(*) from core.vote_casts x
                                       where x.vote_id = v.id and x.position = r.key))
       end as casts_match
  from core.votes v
  join core.chambers ch on ch.id = v.chamber_id
  left join lateral (
    select count(*) filter (where x.position = 'aye')::int as aye,
           count(*) filter (where x.position = 'nay')::int as nay,
           count(*) filter (where x.position in ('present', 'not_voting', 'excused', 'absent', 'paired_aye', 'paired_nay'))::int as other,
           count(*) filter (where x.position in ('do_pass', 'do_not_pass', 'without_recommendation', 'refer'))::int as signatures,
           count(*)::int as total
      from core.vote_casts x where x.vote_id = v.id) c on true
  left join lateral (
    select count(distinct m.person_id)::int as members
      from core.committee_members m
     where m.committee_id = v.committee_id and m.session_id = v.session_id
       and (m.start_date is null or m.start_date <= v.voted_on)
       and (m.end_date is null or m.end_date > v.voted_on)
    having count(*) > 0) cm on v.committee_id is not null;

-- One row per party per roll call: the position more of the party's members took. A tie has
-- none, and independents (and casts with no party) have none.
create view core.vote_party_majorities as
select x.vote_id,
       x.party_at_vote as party,
       count(*) filter (where x.position = 'aye')::int as aye,
       count(*) filter (where x.position = 'nay')::int as nay,
       case when count(*) filter (where x.position = 'aye') > count(*) filter (where x.position = 'nay') then 'aye'
            when count(*) filter (where x.position = 'nay') > count(*) filter (where x.position = 'aye') then 'nay'
       end as majority
  from core.vote_casts x
  join core.votes v on v.id = x.vote_id
 where v.record_kind = 'roll_call'
   and x.party_at_vote is not null
   and x.party_at_vote !~* '^(independent|nonpartisan|no party)'
 group by x.vote_id, x.party_at_vote;

-- One row per cast on a roll call: its lean, its party majority, and whether it broke with it.
-- Signatures on a committee report are not roll call casts and never appear here (rule 9).
create view core.vote_cast_flags as
select x.id as cast_id,
       x.vote_id,
       v.bill_id,
       v.session_id,
       v.chamber_id,
       v.voted_on,
       x.person_id,
       x.position,
       x.party_at_vote,
       x.district_at_vote,
       case when v.direction is null then null
            when x.position = 'aye' then v.direction::int
            when x.position = 'nay' then -v.direction::int
       end as lean,
       pm.majority as party_majority,
       (x.position in ('aye', 'nay') and pm.majority is not null and x.position <> pm.majority) as broke_with_party
  from core.vote_casts x
  join core.votes v on v.id = x.vote_id
  left join core.vote_party_majorities pm on pm.vote_id = x.vote_id and pm.party = x.party_at_vote
 where v.record_kind = 'roll_call' and v.removed_at is null;

-- Members whose lean was +1 on one of a bill's roll calls and -1 on another, in one chamber.
create view core.vote_changed_sides as
select f.bill_id, f.chamber_id, f.person_id,
       count(*)::int as roll_calls,
       count(*) filter (where f.lean = 1)::int as with_bill,
       count(*) filter (where f.lean = -1)::int as against_bill
  from core.vote_cast_flags f
 where f.bill_id is not null and f.person_id is not null and f.lean is not null
 group by f.bill_id, f.chamber_id, f.person_id
having min(f.lean) = -1 and max(f.lean) = 1;

-- Multi-member districts whose members voted differently (aye against nay) on one roll call.
create view core.vote_split_districts as
select x.vote_id, x.district_at_vote as district,
       count(*)::int as members,
       count(*) filter (where x.position = 'aye')::int as aye,
       count(*) filter (where x.position = 'nay')::int as nay
  from core.vote_casts x
  join core.votes v on v.id = x.vote_id
 where v.record_kind = 'roll_call' and v.removed_at is null and x.district_at_vote is not null
 group by x.vote_id, x.district_at_vote
having count(*) > 1
   and count(*) filter (where x.position = 'aye') > 0
   and count(*) filter (where x.position = 'nay') > 0;

-- Party unity per member per session (section 15 formula), with the party-break count.
create view core.party_unity as
select f.person_id, f.session_id, f.chamber_id,
       count(*) filter (where f.position = f.party_majority)::int as with_party,
       count(*)::int as eligible,
       count(*) filter (where f.broke_with_party)::int as broke_with_party,
       round(count(*) filter (where f.position = f.party_majority)::numeric / count(*), 4) as unity
  from core.vote_cast_flags f
 where f.person_id is not null and f.position in ('aye', 'nay') and f.party_majority is not null
 group by f.person_id, f.session_id, f.chamber_id;

-- Default privileges already grant these; granting again in schema.sql's order (section 16)
-- keeps the privilege lists identical, so the drift check compares equal.
revoke all on core.person_source_ids, core.vote_tallies, core.vote_party_majorities,
  core.vote_cast_flags, core.vote_changed_sides, core.vote_split_districts, core.party_unity
  from kestrel_normalizer, kestrel_ingest, kestrel_ml, kestrel_web;
grant select, insert, update, delete on core.person_source_ids, core.vote_tallies,
  core.vote_party_majorities, core.vote_cast_flags, core.vote_changed_sides,
  core.vote_split_districts, core.party_unity to kestrel_normalizer;
grant select on core.person_source_ids, core.vote_tallies, core.vote_party_majorities,
  core.vote_cast_flags, core.vote_changed_sides, core.vote_split_districts, core.party_unity
  to kestrel_ingest, kestrel_ml, kestrel_web;
