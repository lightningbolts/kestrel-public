with
        s as (select district_id, name, code from ml.district_shapes where map_key = %s),
        mem as (
          select s.district_id, r.person_id from s
            join core.person_roles r on r.district_id = s.district_id and r.start_date <= %s::date and (r.end_date is null or r.end_date > %s::date)
        ),
        v as (
          select id, bill_id from core.votes
           where session_id = %s and chamber_id = %s and record_kind = 'roll_call'
             and committee_id is null and removed_at is null
        ),
        -- Each member's latest party in the chamber, for a cast that does not record one. One
        -- hashed lookup, not a subquery per cast: a big chamber has close to a million casts.
        rp as (
          select distinct on (person_id) person_id, party from core.person_roles
           where chamber_id = %s order by person_id, start_date desc
        ),
        -- The vote's bill rides along with each cast, so the counts below never join back to v.
        c0 as (
          select vc.vote_id, v.bill_id, vc.person_id, vc.position,
                 coalesce(vc.party_at_vote, rp.party) as p
            from core.vote_casts vc join v on v.id = vc.vote_id
            left join rp on rp.person_id = vc.person_id
           where vc.person_id is not null
             and vc.position in ('aye', 'nay', 'present', 'not_voting', 'excused', 'absent',
                                 'paired_aye', 'paired_nay')
        ),
        c1 as (
          select vote_id, bill_id, person_id, position, case when p ilike 'dem%%' or p = 'D' then 'D' when p ilike 'rep%%' or p = 'R' then 'R' else 'O' end as party
            from c0
        ),
        -- Each cast with its party's majority on the roll call (aye, nay, or null on a tie), in
        -- one sorted pass. A join to a grouped majority per roll call and party ran as a nested
        -- loop that grouped every cast again for each cast (K-202): the planner guesses a few
        -- hundred casts where a chamber has a hundred thousand or more.
        c as (
          select c1.*,
                 case sign(count(*) filter (where position = 'aye') over w
                           - count(*) filter (where position = 'nay') over w)
                   when 1 then 'aye' when -1 then 'nay' end as maj
            from c1 window w as (partition by vote_id, party)
        ),
        u as (
          select mem.district_id,
                 count(*) filter (where c.position = c.maj) as w, count(*) as n,
                 array_agg(distinct c.bill_id) filter (where c.bill_id is not null) as bills
            from mem join c on c.person_id = mem.person_id
           where c.position in ('aye', 'nay') and c.party in ('D', 'R') and c.maj is not null
           group by mem.district_id
        ),
        mi as (
          select mem.district_id,
                 count(*) filter (where c.position in ('absent', 'excused', 'not_voting')) as w,
                 count(*) as n,
                 array_agg(distinct c.bill_id) filter (where c.bill_id is not null) as bills
            from mem join c on c.person_id = mem.person_id
           group by mem.district_id
        ),
        x as (
          select district_id, 'unity' as measure, round(100.0 * w / n, 1)::float8 as value,
                 bills, 2000 as base from u where n > 0
          union all
          select district_id, 'missed_rate', round(100.0 * w / n, 1)::float8, bills, 3000
            from mi where n > 0
        )
        select %s::text as chamber_id, s.district_id::text as grp, s.name as label, x.measure,
               x.value, coalesce((select array_agg(b.id order by b.last_action_on desc nulls last,
                                                   b.id)
                                    from core.bills b where b.id = any(x.bills)), '{}')
                 as bill_ids,
               null::uuid[] as person_ids,
               (x.base + row_number() over (partition by x.measure/*bt*/
                                            order by nullif(substring(s.code from '([0-9]+)$'), '')::int nulls last, s.code))::int as ord
               /*bt*/
          from x join s on s.district_id = x.district_id
