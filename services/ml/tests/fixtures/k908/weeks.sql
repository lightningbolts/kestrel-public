with i as (
          select date_trunc('week', b.introduced_on)::date as wk, ty.bill_type,
                 array_agg(b.id order by b.id) as ids,
                 (count(*) filter (where b.enacted_on <= %s))::int as enacted_by_now
            from core.bills b cross join lateral unnest(array_remove(array['all', case when b.classification && array['resolution', 'joint resolution', 'concurrent resolution', 'memorial', 'joint memorial', 'concurrent memorial']::text[] then 'resolutions'   when 'bill' = any(b.classification) or cardinality(b.classification) = 0 then 'bills' end, case when 'joint resolution' = any(b.classification) then 'joint-resolutions'   when 'concurrent resolution' = any(b.classification) then 'concurrent-resolutions'   when 'resolution' = any(b.classification) then 'simple-resolutions'   when b.classification && array['memorial', 'joint memorial', 'concurrent memorial']::text[] then 'memorials' end], null)) as ty(bill_type)
           where b.jurisdiction_id = %s and b.removed_at is null
             and b.introduced_on between %s and %s
           group by 1, 2
        ),
        e as (
          select date_trunc('week', b.enacted_on)::date as wk, ty.bill_type,
                 array_agg(b.id order by b.id) as ids
            from core.bills b cross join lateral unnest(array_remove(array['all', case when b.classification && array['resolution', 'joint resolution', 'concurrent resolution', 'memorial', 'joint memorial', 'concurrent memorial']::text[] then 'resolutions'   when 'bill' = any(b.classification) or cardinality(b.classification) = 0 then 'bills' end, case when 'joint resolution' = any(b.classification) then 'joint-resolutions'   when 'concurrent resolution' = any(b.classification) then 'concurrent-resolutions'   when 'resolution' = any(b.classification) then 'simple-resolutions'   when b.classification && array['memorial', 'joint memorial', 'concurrent memorial']::text[] then 'memorials' end], null)) as ty(bill_type)
           where b.jurisdiction_id = %s and b.removed_at is null
             and b.enacted_on between %s and %s
           group by 1, 2
        ),
        ba as (
          select date_trunc('week', a.acted_on)::date as wk, b.id, b.classification, count(*) as n
            from core.bill_actions a join core.bills b on b.id = a.bill_id
           where b.jurisdiction_id = %s and b.removed_at is null and a.removed_at is null
             and a.acted_on between %s and %s
           group by 1, 2, 3
        ),
        a as (
          select b.wk, ty.bill_type, array_agg(b.id order by b.id) as ids, sum(b.n)::int as n
            from ba b cross join lateral unnest(array_remove(array['all', case when b.classification && array['resolution', 'joint resolution', 'concurrent resolution', 'memorial', 'joint memorial', 'concurrent memorial']::text[] then 'resolutions'   when 'bill' = any(b.classification) or cardinality(b.classification) = 0 then 'bills' end, case when 'joint resolution' = any(b.classification) then 'joint-resolutions'   when 'concurrent resolution' = any(b.classification) then 'concurrent-resolutions'   when 'resolution' = any(b.classification) then 'simple-resolutions'   when b.classification && array['memorial', 'joint memorial', 'concurrent memorial']::text[] then 'memorials' end], null)) as ty(bill_type)
           group by 1, 2
        ),
        k as (
          select wk, bill_type from i union select wk, bill_type from e
          union select wk, bill_type from a
        )
        insert into ml.dashboard_weeks
          (scope, bill_type, week, introduced, enacted, acted, actions,
           introduced_count, enacted_count, acted_count, introduced_enacted, computed_at)
        select %s, k.bill_type, k.wk, coalesce(i.ids, '{}'), coalesce(e.ids, '{}'),
               coalesce(a.ids, '{}'), coalesce(a.n, 0),
               coalesce(cardinality(i.ids), 0), coalesce(cardinality(e.ids), 0),
               coalesce(cardinality(a.ids), 0), coalesce(i.enacted_by_now, 0), now()
          from k
          left join i on i.wk = k.wk and i.bill_type = k.bill_type
          left join e on e.wk = k.wk and e.bill_type = k.bill_type
          left join a on a.wk = k.wk and a.bill_type = k.bill_type
