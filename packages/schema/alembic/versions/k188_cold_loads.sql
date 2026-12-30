-- K-188: cold loads under a second (decision 0278; see the .py file). Vote adapters write
-- core.votes all day, so wait for their transactions (decision 0063).
set local lock_timeout = '15min';
set local statement_timeout = '20min';

-- A chamber's roles by start date: the sitting U.S. senators on the national dashboard.
create index person_roles_chamber_start on core.person_roles (chamber_id, start_date);

-- The first day of unbroken service in the listed seat's chamber, for the tenure sort.
alter table ml.member_activity add column service_since date;

-- The national dashboard table in one row (K-188, decision 0278). kestrel_ml.dashboards writes it
-- at the end of each hourly run from ml.national_legislatures(), so /dashboards and the home page
-- read one key instead of six reads over every legislature's panels, figures, and senators.
create table ml.dashboard_national (
  id boolean primary key default true check (id),  -- one row
  payload jsonb not null,                           -- ml.national_legislatures() as of computed_at
  computed_at timestamptz not null
);

-- What legislatures() in apps/web/lib/data/dashboards.ts shapes into the national table: every
-- legislature with its summary panel, the summary figures, every voting chamber, each makeup
-- panel's control and sources, the seats by party, and each state's sitting U.S. senators.
create function ml.national_legislatures() returns jsonb
  language sql stable
  set search_path = pg_catalog
as $$
  select jsonb_build_object(
    'rows', (select coalesce(jsonb_agg(jsonb_build_object(
               'abbr', j.abbr, 'name', j.name, 'title', j.legislature_name, 'kind', j.kind,
               'sessionName', s.name, 'timeZone', j.timezone, 'computedAt', p.computed_at,
               'sources', p.sources, 'facts', p.facts) order by j.name), '[]')
               from core.jurisdictions j
               left join ml.dashboard_panels p on p.scope = j.abbr and p.panel = 'summary'
               left join core.sessions s on s.id = p.session_id
              where j.kind in ('federal', 'state', 'district', 'territory')),
    'figures', (select coalesce(jsonb_agg(jsonb_build_object(
               'scope', f.scope, 'id', f.id, 'chamberId', f.chamber_id, 'grp', f.grp, 'label', f.label,
               'measure', f.measure, 'value', f.value,
               'kind', case when f.bill_ids is null then 'members' else 'bills' end, 'ord', f.ord)
               order by f.scope, f.ord), '[]')
               from ml.dashboard_figures f where f.panel = 'summary'),
    'chambers', (select coalesce(jsonb_agg(jsonb_build_object('abbr', j.abbr, 'id', c.id, 'name', c.name)
               order by j.abbr, case c.kind when 'lower' then 0 when 'upper' then 1 else 2 end, c.id), '[]')
               from core.chambers c join core.jurisdictions j on j.id = c.jurisdiction_id
              where c.kind in ('lower', 'upper', 'unicameral')
                and j.kind in ('federal', 'state', 'district', 'territory')),
    'makeup', (select coalesce(jsonb_agg(jsonb_build_object(
               'scope', p.scope, 'control', p.facts -> 'control', 'computedAt', p.computed_at,
               'sources', p.sources) order by p.scope), '[]')
               from ml.dashboard_panels p where p.panel = 'makeup'),
    'seats', (select coalesce(jsonb_agg(jsonb_build_object(
               'scope', f.scope, 'id', f.id, 'chamberId', f.chamber_id, 'grp', f.grp, 'label', f.label,
               'measure', f.measure, 'value', f.value,
               'kind', case when f.bill_ids is null then 'members' else 'bills' end, 'ord', f.ord)
               order by f.scope, f.ord), '[]')
               from ml.dashboard_figures f
              where f.panel = 'makeup' and f.measure = 'seats' and f.grp <> '*'),
    'senators', (select coalesce(jsonb_agg(z.sen order by z.sen ->> 'abbr', z.sen ->> 'seat'), '[]') from (
               select jsonb_build_object(
                        'abbr', lower(split_part(r.seat_label, ',', 1)), 'id', p.id::text,
                        'name', p.full_name, 'party', r.party, 'seat', r.seat_label,
                        'source', jsonb_build_object('adapter', x.adapter, 'asOf', x.finished_at)) as sen
                 from core.person_roles r join core.people p on p.id = r.person_id
                 left join ingest.runs x on x.id = p.last_run_id
                where r.chamber_id = 'us-upper' and r.seat_label like '%,%'
                  and r.start_date <= current_date and (r.end_date is null or r.end_date > current_date)) z)
  )
$$;

-- The same grants as schema.sql's "on all tables in schema ml", in the same order, so the schema
-- drift check sees identical ACLs.
revoke all on ml.dashboard_national from kestrel_ml, kestrel_web;
grant select, insert, update, delete on ml.dashboard_national to kestrel_ml;
grant select on ml.dashboard_national to kestrel_web;
