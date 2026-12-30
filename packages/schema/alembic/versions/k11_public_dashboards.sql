-- Alembic revision k11_public_dashboards: precomputed public dashboards and district maps (K-11).
-- Written only by kestrel_ml.dashboards as kestrel_ml; read by the web app (spec section 7).

-- One row per panel of a public dashboard. `scope` is a jurisdiction abbreviation ('wa', 'us')
-- or a district map key ('wa-lower', 'us-lower-wa').
create table ml.dashboard_panels (
  scope text not null,
  panel text not null check (panel in (
    'makeup', 'pace', 'topics', 'sponsors', 'committees', 'unity', 'district_map')),
  jurisdiction_id text not null references core.jurisdictions,
  session_id uuid references core.sessions,      -- the session the panel counts; null when none is loaded
  computed_at timestamptz not null,
  sources jsonb not null default '[]',           -- [{"adapter": "wa-wslws", "asOf": "..."}], the runs behind the panel
  facts jsonb not null default '{}',             -- words the panel states that are not counts (majority party, day of session)
  primary key (scope, panel)
);

-- Every number a dashboard shows, with the bills (or members) behind it. The id is derived from
-- the figure's key, so its link stays the same across refreshes.
create table ml.dashboard_figures (
  id uuid primary key,
  scope text not null,
  panel text not null,
  chamber_id text references core.chambers,
  grp text not null,                             -- party, session identifier, topic, person, committee, or district id
  label text not null,
  measure text not null check (measure in (
    'seats', 'introduced', 'passed', 'bills', 'sponsored', 'unity', 'unity_votes')),
  value double precision not null,
  bill_ids uuid[],                               -- the bills behind the number, latest action first
  person_ids uuid[],                             -- the members behind a seat count
  ord integer not null,
  foreign key (scope, panel) references ml.dashboard_panels on delete cascade,
  unique nulls not distinct (scope, panel, chamber_id, grp, measure),
  check ((bill_ids is null) <> (person_ids is null))
);
create index dashboard_figures_panel on ml.dashboard_figures (scope, panel, ord);

-- One district map per chamber (per state for the U.S. House), drawn from core.districts.
create table ml.district_maps (
  map_key text primary key,                      -- 'wa-lower', 'wa-upper', 'us-lower-wa'
  jurisdiction_id text not null references core.jurisdictions,  -- the state on the map
  chamber_id text not null references core.chambers,
  name text not null,                            -- 'Washington, House of Representatives'
  width real not null,                           -- the SVG viewBox
  height real not null,
  computed_at timestamptz not null
);

-- Simplified district outlines as SVG path data in the map's viewBox, and who holds each seat.
create table ml.district_shapes (
  map_key text not null references ml.district_maps on delete cascade,
  district_id uuid not null references core.districts on delete cascade,
  code text not null,
  name text not null,
  seats smallint not null,
  path text not null,
  members jsonb not null default '[]',           -- [{"id", "name", "party", "seat"}], the current members
  bills_figure_id uuid references ml.dashboard_figures on delete set null, -- bills its members sponsor
  primary key (map_key, district_id)
);

-- The same grants as schema.sql's "on all tables in schema ml", in the same order, so the schema
-- drift check sees identical ACLs.
revoke all on ml.dashboard_panels, ml.dashboard_figures, ml.district_maps, ml.district_shapes
  from kestrel_ml, kestrel_web;
grant select, insert, update, delete on ml.dashboard_panels, ml.dashboard_figures, ml.district_maps,
  ml.district_shapes to kestrel_ml;
grant select on ml.dashboard_panels, ml.dashboard_figures, ml.district_maps, ml.district_shapes
  to kestrel_web;

-- The dashboard job names each panel's sources from the runs behind its rows.
grant select on ingest.runs to kestrel_ml;
