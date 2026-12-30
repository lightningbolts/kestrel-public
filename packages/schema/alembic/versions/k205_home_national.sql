-- K-205: the home page's national lists in one row (decision 0289; see the .py file).

-- The home page's heavy national reads in one row. kestrel_ml.dashboards writes it each hourly
-- run from ml.home_national(), so the home page reads one key instead of scanning every
-- legislature's bill actions and floor votes while a reader waits (AGENTS.md rule 25).
create table ml.dashboard_home (
  id boolean primary key default true check (id),  -- one row
  payload jsonb not null,                           -- ml.home_national() as of computed_at
  computed_at timestamptz not null
);

-- What the home page lists across legislatures (apps/web/app/(public)/(home)/page.tsx), the same
-- reads as recentActionsNational, recentFloorVotesNational and floorVoteCountNational in
-- apps/web/lib/data/public.ts: each bill's newest action in the last `n_days` days by its own
-- legislature's date, at most `n_each` bills from each legislature; the newest `n_votes`
-- floor roll calls with their tallies; and how many floor roll calls there are in all.
create function ml.home_national(n_days int default 7, n_each int default 2,
                                 n_actions int default 12, n_votes int default 6) returns jsonb
  language sql stable
  set search_path = pg_catalog
as $$
  with recent as (
    select a.bill_id, a.acted_on, a.ordinal, a.description, a.last_run_id, j.abbr,
           row_number() over (partition by a.bill_id order by a.acted_on desc, a.ordinal desc) as nth
      from core.bill_actions a
      join core.bills b on b.id = a.bill_id and b.removed_at is null
      join core.jurisdictions j on j.id = b.jurisdiction_id
                               and j.kind in ('state', 'district', 'territory', 'federal')
     where a.removed_at is null
       and a.acted_on > current_date - (n_days + 2)
       and a.acted_on > (now() at time zone j.timezone)::date - n_days
       and a.acted_on <= (now() at time zone j.timezone)::date
  ), ranked as (
    select r.*, row_number() over (partition by r.abbr order by r.acted_on desc, r.bill_id) as k
      from recent r where r.nth = 1
  ), action_rows as (
    select b.id as "billId", b.identifier, coalesce(b.short_title, b.title) as title,
           '/bills/' || j.abbr || '/' || s.identifier || '/' || lower(b.bill_type) || '-' || b.base_number as path,
           x.acted_on as "actedOn", x.description, r.adapter, x.abbr,
           (select max(y.finished_at) from ingest.runs y
             where y.adapter = r.adapter and y.status = 'succeeded') as "asOf"
      from ranked x
      join core.bills b on b.id = x.bill_id
      join core.jurisdictions j on j.id = b.jurisdiction_id
      join core.sessions s on s.id = b.session_id
      left join ingest.runs r on r.id = x.last_run_id
     where x.k <= n_each
     order by x.acted_on desc, x.abbr, b.identifier
     limit n_actions
  ), newest as (
    select v.id, v.voted_on, v.voted_at
      from core.chambers ch
      join core.jurisdictions j on j.id = ch.jurisdiction_id
                               and j.kind in ('state', 'district', 'territory', 'federal')
     cross join lateral (
       select v.id, v.voted_on, v.voted_at from core.votes v
        where v.chamber_id = ch.id and v.committee_id is null and v.record_kind = 'roll_call'
          and v.removed_at is null
        order by v.voted_on desc, v.voted_at desc nulls last
        limit n_votes) v
     order by v.voted_on desc, v.voted_at desc nulls last
     limit n_votes
  ), vote_rows as (
    select v.id, v.chamber_id as "chamberId", ch.name as "chamberName", ch.seats as "chamberSeats",
           null::text as "committeeName", v.voted_on as "votedOn", v.motion, v.motion_kind as "motionKind",
           v.threshold, v.record_kind as "recordKind", v.result, v.reported_counts as "reportedCounts",
           v.counts_match as "countsMatch", r.adapter, j.abbr,
           (select max(x.finished_at) from ingest.runs x
             where x.adapter = r.adapter and x.status = 'succeeded') as "asOf",
           case when b.classification && array['appointment'] then 'Appointment ' || b.identifier
                when b.classification && array['nomination'] then 'Nomination ' || b.identifier
                else b.identifier end as "billIdentifier",
           case when b.id is null then null else
             '/bills/' || j.abbr || '/' || s.identifier || '/' || lower(b.bill_type) || '-' || b.base_number end as "billPath",
           (select count(*)::int from core.vote_casts c where c.vote_id = v.id and c.position = 'aye') as aye,
           (select count(*)::int from core.vote_casts c where c.vote_id = v.id and c.position = 'nay') as nay,
           (select count(*)::int from core.vote_casts c where c.vote_id = v.id) as casts,
           n.voted_on, n.voted_at
      from newest n
      join core.votes v on v.id = n.id
      join core.chambers ch on ch.id = v.chamber_id
      join core.jurisdictions j on j.id = ch.jurisdiction_id
      left join core.bills b on b.id = v.bill_id
      left join core.sessions s on s.id = b.session_id
      left join ingest.runs r on r.id = v.last_run_id
  )
  select jsonb_build_object(
    'actions', coalesce((select jsonb_agg(to_jsonb(a) order by a."actedOn" desc, a.abbr, a.identifier)
                           from action_rows a), '[]'::jsonb),
    'votes', coalesce((select jsonb_agg(to_jsonb(v) - 'voted_on' - 'voted_at'
                                        order by v.voted_on desc, v.voted_at desc nulls last)
                         from vote_rows v), '[]'::jsonb),
    'voteTotal', case when (select count(*) from vote_rows) < n_votes then (select count(*) from vote_rows)
                      else (select count(*)::int
                              from core.votes v
                              join core.chambers ch on ch.id = v.chamber_id
                              join core.jurisdictions j on j.id = ch.jurisdiction_id
                             where j.kind in ('state', 'district', 'territory', 'federal')
                               and v.committee_id is null and v.record_kind = 'roll_call'
                               and v.removed_at is null) end
  )
$$;

-- The same grants as schema.sql's "on all tables in schema ml", in the same order, so the schema
-- drift check sees identical ACLs.
revoke all on ml.dashboard_home from kestrel_ml, kestrel_web;
grant select, insert, update, delete on ml.dashboard_home to kestrel_ml;
grant select on ml.dashboard_home to kestrel_web;
