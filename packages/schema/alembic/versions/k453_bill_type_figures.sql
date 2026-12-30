-- Alembic revision k453_bill_type_figures: dashboard figures for each bill type (K-453, decision
-- 0509; see the .py file).

-- Every bill figure of a dashboard panel again for one bill-type group. The "All" group is the
-- panel's own rows in ml.dashboard_figures, so their ids and links stay as they were. Written by
-- kestrel_ml.dashboards in the same statement as the panel's "All" rows; a group with no bills in
-- the panel's session has no rows. Figures that do not count bills (seats, party unity, missed
-- votes, district shape, residents per seat) have no type rows.
create table ml.dashboard_type_figures (
  id uuid primary key,                           -- derived from the figure's key and its bill type
  scope text not null,
  panel text not null,
  bill_type text not null check (bill_type in (
    'bills', 'resolutions', 'joint-resolutions', 'concurrent-resolutions', 'simple-resolutions',
    'memorials')),
  chamber_id text references core.chambers,
  grp text not null,                             -- as in ml.dashboard_figures
  label text not null,
  measure text not null check (measure in (
    'introduced', 'passed', 'bills', 'sponsored', 'enacted', 'enactment_rate', 'acted_7d',
    'actions_per_week', 'median_days', 'multi_sponsor', 'bipartisan_share', 'top_topic',
    'share_change', 'referred', 'reported', 'reported_share', 'waiting', 'passed_share',
    'cosponsor_bipartisan')),
  value double precision not null,
  bill_ids uuid[] not null,                      -- the bills behind the number, latest action first
  ord integer not null,
  foreign key (scope, panel) references ml.dashboard_panels on delete cascade,
  unique nulls not distinct (scope, panel, bill_type, chamber_id, grp, measure)
);
-- The national map's summary figures for one bill type, across every legislature.
create index dashboard_type_figures_summary on ml.dashboard_type_figures (bill_type)
  where panel = 'summary';

-- Each district's figures for each bill type: {"<bill type>": {"<measure>": {"id", "value", "bills"}}}.
alter table ml.district_shapes add column type_figures jsonb not null default '{}';

-- The same grants as schema.sql's "on all tables in schema ml", in the same order, so the schema
-- drift check sees identical ACLs.
revoke all on ml.dashboard_type_figures from kestrel_ml, kestrel_web;
grant select, insert, update, delete on ml.dashboard_type_figures to kestrel_ml;
grant select on ml.dashboard_type_figures to kestrel_web;
