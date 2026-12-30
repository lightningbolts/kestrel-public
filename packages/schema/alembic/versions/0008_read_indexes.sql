-- Alembic revision 0008: indexes for the public pages' reads, and a vote_cast_flags view that
-- reads party majorities one vote at a time (docs/decisions/0062-site-speed.md).
-- Ingest jobs write these tables nearly all the time, and the 50-state load keeps a write
-- transaction open for up to about 6 minutes, so wait up to 15 minutes for writers to finish
-- (decision 0063). Each index builds in a second or two; writers wait meanwhile, readers do not.
set local lock_timeout = '15min';
set local statement_timeout = '20min';

-- Every sponsor of one bill, linked to a person or not: the bill page's sponsor list.
-- bill_sponsors_person skips sponsors with no person, so the list scanned the table.
create index bill_sponsors_bill on core.bill_sponsors (bill_id);

-- Each party's casts on one vote, with their positions, for a cast's party majority.
-- About an eighth of the casts carry a party, so the index is small.
create index vote_casts_party on core.vote_casts (vote_id, party_at_vote) include (position)
  where party_at_vote is not null;

-- Same columns and the same rule as before (a party majority as in core.vote_party_majorities),
-- but read for each cast's own vote and party, so a filter on a person or a session no longer
-- groups every roll call in the table.
create or replace view core.vote_cast_flags as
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
  left join lateral (
    select case when count(*) filter (where y.position = 'aye') > count(*) filter (where y.position = 'nay') then 'aye'
                when count(*) filter (where y.position = 'nay') > count(*) filter (where y.position = 'aye') then 'nay'
           end as majority
      from core.vote_casts y
     where y.vote_id = x.vote_id and y.party_at_vote = x.party_at_vote and y.party_at_vote is not null
       and x.party_at_vote !~* '^(independent|nonpartisan|no party)') pm on true
 where v.record_kind = 'roll_call' and v.removed_at is null;
