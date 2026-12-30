-- Frozen K-594/K-595 query for K-898 fixture parity only.
with j as (
  select j.id, j.abbr, j.timezone, (%s::timestamptz at time zone j.timezone)::date as today
    from core.jurisdictions j where j.kind = any(%s::text[])),
 cur as (
  select j.*, s.id as session_id, s.start as session_start,
    (j.today::timestamp at time zone j.timezone) as day_start
    from j left join lateral (
      select x.id, coalesce(x.start_date, case when x.identifier ~ '^(19|20)[0-9]{2}' then make_date(left(x.identifier, 4)::int, 1, 1) end, (select min(a.acted_on) from core.bills b   join core.bill_actions a on a.bill_id = b.id and a.removed_at is null  where b.session_id = x.id and b.removed_at is null)) as start from core.sessions x
       where x.jurisdiction_id = j.id and x.kind in ('biennium', 'congress', 'regular')
         and x.parent_id is null and coalesce(x.start_date, case when x.identifier ~ '^(19|20)[0-9]{2}' then make_date(left(x.identifier, 4)::int, 1, 1) end, (select min(a.acted_on) from core.bills b   join core.bill_actions a on a.bill_id = b.id and a.removed_at is null  where b.session_id = x.id and b.removed_at is null)) <= j.today
         and exists (select from core.bills b
                      where b.session_id = x.id and b.removed_at is null)
       order by coalesce(x.start_date, case when x.identifier ~ '^(19|20)[0-9]{2}' then make_date(left(x.identifier, 4)::int, 1, 1) end, (select min(a.acted_on) from core.bills b   join core.bill_actions a on a.bill_id = b.id and a.removed_at is null  where b.session_id = x.id and b.removed_at is null)) desc, x.identifier desc limit 1
    ) s on true)
 select c.id, c.abbr, c.today, c.session_start,
   o.total, o.d30, o.yr, o.newest, case when o.adapter is null then null else jsonb_build_object('adapter', o.adapter, 'asOf', (select max(r.finished_at) from ingest.runs r where r.adapter = o.adapter   and r.status = 'succeeded' and (r.jurisdiction_id = c.id or r.jurisdiction_id is null))) end,
   h.upcoming, h.held, si.n, case when h.adapter is null then null else jsonb_build_object('adapter', h.adapter, 'asOf', (select max(r.finished_at) from ingest.runs r where r.adapter = h.adapter   and r.status = 'succeeded' and (r.jurisdiction_id = c.id or r.jurisdiction_id is null))) end,
   st.sections, st.changed, st.bills, case when st.adapter is null then null else jsonb_build_object('adapter', st.adapter, 'asOf', (select max(r.finished_at) from ingest.runs r where r.adapter = st.adapter   and r.status = 'succeeded' and (r.jurisdiction_id = c.id or r.jurisdiction_id is null))) end
 from cur c
 left join lateral (
   select count(*)::int as total,
     (count(*) filter (where e.signed_on > c.today - 30
        and e.signed_on <= c.today))::int as d30,
     (count(*) filter (where e.signed_on >= date_trunc('year', c.today)::date
        and e.signed_on <= c.today))::int as yr,
     max(e.signed_on) as newest,
     (select r.adapter from core.executive_orders y join ingest.runs r on r.id = y.last_run_id
       where y.jurisdiction_id = c.id order by y.changed_at desc limit 1) as adapter
   from core.executive_orders e where e.jurisdiction_id = c.id having count(*) > 0
 ) o on true
 left join lateral (
   select
     (count(*) filter (where x.status <> 'cancelled' and x.starts_at >= c.day_start
        and x.starts_at < ((c.today + %s::int)::timestamp at time zone c.timezone)))::int
        as upcoming,
     (count(*) filter (where x.status <> 'cancelled' and c.session_start is not null
        and x.starts_at >= (c.session_start::timestamp at time zone c.timezone)
        and x.starts_at < c.day_start))::int as held,
     (select r.adapter from core.hearings y join ingest.runs r on r.id = y.last_run_id
       where y.jurisdiction_id = c.id and y.removed_at is null
       order by y.starts_at desc limit 1) as adapter
   from core.hearings x where x.jurisdiction_id = c.id and x.removed_at is null
   having count(*) > 0
 ) h on true
 left join lateral (
   select case when not exists (
       select 1 from core.hearings y join core.hearing_items yi on yi.hearing_id = y.id
        where y.jurisdiction_id = c.id and y.removed_at is null
          and y.starts_at >= c.day_start - make_interval(days => %s::int)
          and (exists (select 1 from core.testimony t where t.hearing_item_id = yi.id)
            or exists (select 1 from core.testimony_counts tc
              where tc.hearing_item_id = yi.id)))
     then null else coalesce((select sum(t.people_count) from core.testimony t
       join core.hearing_items hi on hi.id = t.hearing_item_id
       join core.hearings x on x.id = hi.hearing_id
      where x.jurisdiction_id = c.id and x.removed_at is null and x.status <> 'cancelled'
        and c.session_start is not null
        and x.starts_at >= (c.session_start::timestamp at time zone c.timezone)
        and x.starts_at < c.day_start), 0)
     + coalesce((select sum(tc.individual_count) from core.testimony_counts tc
       join core.hearing_items hi on hi.id = tc.hearing_item_id
       join core.hearings x on x.id = hi.hearing_id
      where x.jurisdiction_id = c.id and x.removed_at is null and x.status <> 'cancelled'
        and c.session_start is not null
        and x.starts_at >= (c.session_start::timestamp at time zone c.timezone)
        and x.starts_at < c.day_start), 0) end::int as n
 ) si on h.upcoming is not null
 left join lateral (
   select sum(n.section_count)::int as sections,
     (select count(distinct l.cite) from core.statute_bill_links l
       join core.bills b on b.id = l.bill_id
      where l.jurisdiction_id = c.id and b.session_id = c.session_id
        and b.removed_at is null)::int as changed,
     (select count(distinct l.bill_id) from core.statute_bill_links l
       join core.bills b on b.id = l.bill_id
      where l.jurisdiction_id = c.id and b.session_id = c.session_id
        and b.removed_at is null)::int as bills,
     (select r.adapter from core.statute_nodes y join ingest.runs r on r.id = y.last_run_id
       where y.jurisdiction_id = c.id and y.depth = 0 and y.removed_at is null
       order by y.changed_at desc limit 1) as adapter
   from core.statute_nodes n
  where n.jurisdiction_id = c.id and n.depth = 0 and n.removed_at is null
  having count(*) > 0
 ) st on true
