with
        s as (select district_id, name, code from ml.district_shapes where map_key = %s),
        mem as (
          select s.district_id, r.person_id from s
            join core.person_roles r on r.district_id = s.district_id and r.start_date <= %s::date and (r.end_date is null or r.end_date > %s::date)
        ),
        sp as (
          select distinct b.id as bill, b.introduced_on, b.classification as cls, bs.person_id,
                 bs.kind = 'primary' as prime
            from core.bill_sponsors bs join core.bills b on b.id = bs.bill_id
           where b.session_id = %s and b.removed_at is null and bs.removed_on is null
             and bs.person_id is not null and bs.kind in ('primary', 'cosponsor')
        ),
        pp as (
          select sp.*, (
                   select case when r.party ilike 'dem%%' or r.party = 'D' then 'D' when r.party ilike 'rep%%' or r.party = 'R' then 'R' else 'O' end
                     from core.person_roles r join core.chambers ch on ch.id = r.chamber_id
                    where r.person_id = sp.person_id and ch.jurisdiction_id = %s
                    order by (r.start_date <= coalesce(sp.introduced_on, %s::date) and (r.end_date is null or r.end_date > coalesce(sp.introduced_on, %s::date))) desc, r.start_date desc limit 1) as party
            from sp
        ),
        -- Each bill's sponsor count and parties, grouped once and kept (materialized), then each
        -- prime sponsorship with its bill's facts before the members join. Joining the members
        -- first left the planner guessing one row there, so it ran a nested loop that grouped
        -- every sponsor row again for each member's bill: Wisconsin lists about ten primary
        -- sponsors a bill, and its Senate timed out on every run (K-492). Kept, the grouping runs
        -- once whatever join the planner picks, and the members are the only side a loop can run
        -- over: never more rows than seats.
        bb as materialized (
          select bill, cls, count(distinct person_id) as n,
                 bool_or(party = 'D') and bool_or(party = 'R') as bip
            from pp group by bill, cls
        ),
        pb as materialized (
          select pp.person_id, bb.bill, bb.bip, bb.cls
            from pp join bb on bb.bill = pp.bill and bb.n >= 2
           where pp.prime
        ),
        mb as (
          select distinct mem.district_id, pb.bill, pb.bip, pb.cls
            from mem join pb on pb.person_id = mem.person_id
        ),
        x as (
          select mb.district_id, 'cosponsor_bipartisan' as measure, ty.bill_type,
                 round(100.0 * count(*) filter (where bip) / count(*), 1)::float8 as value,
                 array_agg(bill) as bills, 4000 as base
            from mb cross join lateral unnest(array_remove(array['all', case when mb.cls && array['resolution', 'joint resolution', 'concurrent resolution', 'memorial', 'joint memorial', 'concurrent memorial']::text[] then 'resolutions'   when 'bill' = any(mb.cls) or cardinality(mb.cls) = 0 then 'bills' end, case when 'joint resolution' = any(mb.cls) then 'joint-resolutions'   when 'concurrent resolution' = any(mb.cls) then 'concurrent-resolutions'   when 'resolution' = any(mb.cls) then 'simple-resolutions'   when mb.cls && array['memorial', 'joint memorial', 'concurrent memorial']::text[] then 'memorials' end], null)) as ty(bill_type)
           -- With no Democratic or Republican sponsor at all (Nebraska, Puerto Rico), no bill
           -- can be bipartisan: the map states the reason instead of a 0 in every district.
           where exists (select from pp where pp.party in ('D', 'R'))
           group by mb.district_id, ty.bill_type
        )
        select %s::text as chamber_id, s.district_id::text as grp, s.name as label, x.measure,
               x.value, coalesce((select array_agg(b.id order by b.last_action_on desc nulls last,
                                                   b.id)
                                    from core.bills b where b.id = any(x.bills)), '{}')
                 as bill_ids,
               null::uuid[] as person_ids,
               (x.base + row_number() over (partition by x.measure, x.bill_type
                                            order by nullif(substring(s.code from '([0-9]+)$'), '')::int nulls last, s.code))::int as ord
               , x.bill_type
          from x join s on s.district_id = x.district_id
