-- The K-175 coverage measures. measures.py fills in the day, the panel, map mode, and score lists,
-- and the non-state FIPS codes; a doubled brace is a literal one.
with p as (select {today}::date as today),
j as (
  select id, abbr, kind from core.jurisdictions
   where kind in ('state', 'district', 'territory', 'federal')
),
ch as (
  select c.id, c.jurisdiction_id, c.seats from core.chambers c join j on j.id = c.jurisdiction_id
   where c.kind <> 'joint'
),
-- The sessions each dashboard counts (kestrel_ml.dashboards.figures.figure_session, decision
-- 0266), so the grid measures what the pages show: bills on the summary panel, and votes on the
-- unity panel, which the job writes only for a session with floor roll calls.
sess as (
  select j.id as jurisdiction_id, dp.session_id as id
    from j join ml.dashboard_panels dp on dp.scope = j.abbr and dp.panel = 'summary'
   where dp.session_id is not null
),
vsess as (
  select sess.jurisdiction_id, coalesce(u.session_id, sess.id) as id
    from sess join j on j.id = sess.jurisdiction_id
    left join ml.dashboard_panels u on u.scope = j.abbr and u.panel = 'unity'
),
-- A session row in progress today, as the health check counts it (decision 0107).
live as (
  select distinct s.jurisdiction_id from core.sessions s
   where s.start_date <= (select today from p)
     and (s.end_date is null or s.end_date >= (select today from p))
     and not exists (select from core.sessions c where c.parent_id = s.id and c.kind = 'regular'
                      and c.start_date is not null)
),
b as (
  select b.id, b.origin_chamber_id as chamber_id
    from core.bills b join sess on sess.id = b.session_id
   where b.removed_at is null and b.origin_chamber_id is not null
),
bills_c as (select chamber_id, count(*)::float8 as n from b group by 1),
versions_c as (
  select b.chamber_id, count(*)::float8 as n, count(v.text_sha256)::float8 as k
    from core.bill_versions v join b on b.id = v.bill_id where v.removed_at is null group by 1
),
-- Actions are read once and grouped by bill (K-1172, decision 0958): looking each bill up on its own
-- took most of the query's time.
acted as (
  select a.bill_id, max(a.acted_on) filter (where a.acted_on <= (select today from p)) as last_on
    from core.bill_actions a join b on b.id = a.bill_id where a.removed_at is null group by 1
),
actions_c as (
  select b.chamber_id, count(*)::float8 as n, count(acted.bill_id)::float8 as k,
         max(acted.last_on) as last_on
    from b left join acted on acted.bill_id = b.id group by 1
),
sponsors_c as (
  select b.chamber_id, count(*)::float8 as n,
         count(*) filter (where s.person_id is not null or s.committee_id is not null)::float8 as k
    from core.bill_sponsors s join b on b.id = s.bill_id where s.kind = 'primary' group by 1
),
v as (
  select v.id, v.chamber_id, v.voted_on from core.votes v join vsess on vsess.id = v.session_id
   where v.record_kind = 'roll_call' and v.committee_id is null and v.removed_at is null
),
votes_c as (
  select chamber_id, count(*)::float8 as n,
         max(voted_on) filter (where voted_on <= (select today from p)) as last_on
    from v group by 1
),
casts_c as (
  select v.chamber_id, count(*)::float8 as n, count(c.person_id)::float8 as k
    from core.vote_casts c join v on v.id = c.vote_id group by 1
),
cm as (
  select c.id, c.chamber_id, c.jurisdiction_id,
         exists (select from core.committee_members m
                  where m.committee_id = c.id
                    and m.session_id in (select s.id from core.sessions s
                                          join sess on s.id = sess.id or s.parent_id = sess.id
                                         where sess.jurisdiction_id = c.jurisdiction_id)) as has
    from core.committees c where c.active and c.chamber_id is not null
),
cm_c as (select chamber_id, count(*)::float8 as n, count(*) filter (where has)::float8 as k from cm group by 1),
-- Voting members only (K-174, decision 0263): delegates and tribal representatives hold no seat.
roles_c as (
  select r.chamber_id, count(distinct r.person_id) filter (where r.voting)::float8 as n,
         count(distinct r.person_id) filter (where not r.voting)::float8 as k
    from core.person_roles r
   where r.start_date <= (select today from p) and (r.end_date is null or r.end_date > (select today from p))
   group by 1
),
dist_c as (
  select d.chamber_id, sum(d.seats)::float8 as n, count(*)::float8 as k
    from core.districts d
   where d.valid_from <= (select today from p) and (d.valid_to is null or d.valid_to > (select today from p))
     and not (d.chamber_id = 'us-lower' and left(coalesce(d.geoid, ''), 2) in ({non_state}))
   group by 1
),
panel_c as (
  select dp.scope, dp.panel, dp.facts,
         (select count(*) from ml.dashboard_figures f where f.scope = dp.scope and f.panel = dp.panel)::float8 as n
    from ml.dashboard_panels dp
),
mode_c as (
  select f.scope, f.measure, count(*)::float8 as n from ml.dashboard_figures f
   where f.panel <> 'district_map' group by 1, 2
),
map_c as (
  select m.chamber_id, f.measure, count(*)::float8 as n
    from ml.district_maps m join ml.dashboard_figures f on f.scope = m.map_key and f.panel = 'district_map'
   group by 1, 2
),
map_reasons as (
  select m.chamber_id, jsonb_object_agg(r.key, r.value) as reasons
    from ml.district_maps m join ml.dashboard_panels dp on dp.scope = m.map_key and dp.panel = 'district_map'
    cross join lateral jsonb_each(case when jsonb_typeof(dp.facts -> 'reasons') = 'object'
                                       then dp.facts -> 'reasons' else '{{}}'::jsonb end) r
   group by 1
),
cells as (
  -- Chamber measures.
  select ch.jurisdiction_id, ch.id as chamber_id, x.measure, ''::text as item, x.value, x.expected,
         x.detail
    from ch
    left join bills_c bc on bc.chamber_id = ch.id
    left join versions_c vc on vc.chamber_id = ch.id
    left join actions_c ac on ac.chamber_id = ch.id
    left join sponsors_c sc on sc.chamber_id = ch.id
    left join votes_c tc on tc.chamber_id = ch.id
    left join casts_c cc on cc.chamber_id = ch.id
    left join cm_c mc on mc.chamber_id = ch.id
    left join roles_c rc on rc.chamber_id = ch.id
    left join dist_c dc on dc.chamber_id = ch.id
    cross join lateral (values
      ('bills', coalesce(bc.n, 0), null::float8, jsonb_build_object('bills', coalesce(bc.n, 0))),
      ('versions_text', vc.k / nullif(vc.n, 0), null, jsonb_build_object('versions', coalesce(vc.n, 0), 'with_text', coalesce(vc.k, 0))),
      ('actions', ac.k / nullif(ac.n, 0), null, jsonb_build_object('bills', coalesce(ac.n, 0), 'with_action', coalesce(ac.k, 0))),
      ('sponsors_linked', sc.k / nullif(sc.n, 0), null, jsonb_build_object('prime_sponsors', coalesce(sc.n, 0), 'matched', coalesce(sc.k, 0))),
      ('roll_calls', coalesce(tc.n, 0), null, jsonb_build_object('roll_calls', coalesce(tc.n, 0))),
      ('casts_linked', cc.k / nullif(cc.n, 0), null, jsonb_build_object('casts', coalesce(cc.n, 0), 'linked', coalesce(cc.k, 0))),
      ('committees', coalesce(mc.n, 0), null, jsonb_build_object('committees', coalesce(mc.n, 0))),
      ('committees_with_members', mc.k / nullif(mc.n, 0), null, jsonb_build_object('committees', coalesce(mc.n, 0), 'with_members', coalesce(mc.k, 0))),
      ('seats_sitting', coalesce(rc.n, 0), ch.seats::float8, jsonb_build_object('sitting', coalesce(rc.n, 0), 'seats', ch.seats, 'non_voting', coalesce(rc.k, 0))),
      ('district_seats', coalesce(dc.n, 0), ch.seats::float8, jsonb_build_object('districts', coalesce(dc.k, 0), 'seats', ch.seats)),
      ('days_since_vote', ((select today from p) - tc.last_on)::float8, null, jsonb_build_object('last_vote', tc.last_on))
    ) as x(measure, value, expected, detail)
   -- Senators sit for whole states, so the Senate has no districts to count.
   where not (x.measure = 'district_seats' and ch.id = 'us-upper')
  union all
  -- Jurisdiction measures: the last action, the dashboard panels, the national map modes.
  select j.id, '', 'days_since_action', '',
         ((select today from p) - (select max(last_on) from actions_c a join ch on ch.id = a.chamber_id
                                    where ch.jurisdiction_id = j.id))::float8,
         null, '{{}}'::jsonb
    from j
  union all
  select j.id, '', 'panel', pn.panel, case when pc.n > 0 then 1 else 0 end, null,
         jsonb_build_object('figures', coalesce(pc.n, 0), 'stated',
                            coalesce(pc.facts -> 'reasons' ->> pn.panel, pc.facts ->> 'reason'))
    from j cross join unnest(array[{panels}]) as pn(panel)
    left join panel_c pc on pc.scope = j.abbr and pc.panel = pn.panel
  union all
  select j.id, '', 'map_mode', mm.mode, case when mc.n > 0 then 1 else 0 end, null,
         jsonb_build_object('measure', mm.measure, 'figures', coalesce(mc.n, 0), 'stated',
                            (select pc.facts -> 'reasons' ->> mm.measure from panel_c pc
                              where pc.scope = j.abbr and pc.panel = 'summary'))
    from j cross join (values {modes}) as mm(mode, measure)
    left join mode_c mc on mc.scope = j.abbr and mc.measure = mm.measure
   where (mm.mode = 'senate') = (j.kind = 'federal')
  union all
  select ch.jurisdiction_id, ch.id, 'score', sc.score, case when m.n > 0 then 1 else 0 end, null,
         jsonb_build_object('measure', sc.measure, 'figures', coalesce(m.n, 0), 'stated',
                            mr.reasons ->> sc.measure)
    from ch cross join (values {scores}) as sc(score, measure)
    left join map_c m on m.chamber_id = ch.id and m.measure = sc.measure
    left join map_reasons mr on mr.chamber_id = ch.id
   where exists (select from ml.district_maps dm where dm.chamber_id = ch.id)
)
select c.jurisdiction_id, c.chamber_id, c.measure, c.item, c.value, c.expected,
       c.detail || jsonb_build_object('in_session', l.jurisdiction_id is not null) as detail,
       sess.id::text as session_id
  from cells c
  left join sess on sess.jurisdiction_id = c.jurisdiction_id
  left join live l on l.jurisdiction_id = c.jurisdiction_id
 order by 1, 2, 3, 4
