-- Alembic revision k175_coverage: the coverage grid (K-175, decision 0265).
-- The coverage grid (K-175, docs/decisions/0265-coverage-grid.md): one row per jurisdiction,
-- chamber, and measure, written each night by kestrel_ingest.coverage on the worker (rule 24).
-- A cell below its expected value needs a reason (an accepted gap in the capability registry, or
-- one the data states, such as no session in progress); one without a reason, or one that fell
-- since the last run, opens an ingest.coverage_incidents row and alerts the health channels.
create table ingest.coverage (
  jurisdiction_id text not null,                 -- core.jurisdictions.id (no foreign key: rebuilt from core each night)
  chamber_id text not null default '',           -- '' for a measure of the whole jurisdiction
  measure text not null check (measure in (
    'bills', 'versions_text', 'actions', 'sponsors_linked', 'roll_calls', 'casts_linked',
    'committees', 'committees_with_members', 'seats_sitting', 'district_seats',
    'days_since_action', 'days_since_vote', 'panel', 'map_mode', 'score')),
  item text not null default '',                 -- the panel, map mode, or score a figure measure checks
  session_id uuid,                               -- the session measured (core.sessions.id; ingest rows are rebuilt from core)
  value double precision,                        -- null when there is nothing to measure
  expected double precision,                     -- the value the cell must reach (at most, for the days measures)
  status text not null check (status in ('ok', 'gap', 'missing')),  -- gap: short with a reason; missing: short with none
  reason text,                                   -- why the cell is short, when status is 'gap'
  detail jsonb not null default '{}',            -- the counts behind the value
  previous_value double precision,               -- the value at the last run
  measured_at timestamptz not null,
  primary key (jurisdiction_id, chamber_id, measure, item)
);

-- One row per coverage alert: a cell short with no reason ('missing'), or one that fell since the
-- last run ('drop'). Closed when the cell is no longer missing, or a drop when the value is back.
create table ingest.coverage_incidents (
  jurisdiction_id text not null,
  chamber_id text not null default '',
  measure text not null,
  item text not null default '',
  opened_at timestamptz not null,
  reason text not null check (reason in ('missing', 'drop')),
  detail jsonb not null default '{}',            -- the value, the expected value, the value before a drop
  closed_at timestamptz,
  notices jsonb not null default '{}',           -- {"alert:email": "<time>", "recovery:ntfy": "<time>", ...}
  primary key (jurisdiction_id, chamber_id, measure, item, reason, opened_at)
);
create unique index coverage_incidents_open on ingest.coverage_incidents
  (jurisdiction_id, chamber_id, measure, item, reason) where closed_at is null;

-- The same grants as schema.sql's "on all tables in schema ingest", in the same order, so the
-- schema drift check sees identical ACLs; then the job's delete (a measure no longer computed)
-- and the readers: the web app (the Coverage page, K-176).
revoke all on ingest.coverage, ingest.coverage_incidents from kestrel_ingest, kestrel_normalizer;
grant select, insert, update on ingest.coverage, ingest.coverage_incidents to kestrel_ingest, kestrel_normalizer;
grant delete on ingest.coverage to kestrel_ingest;
grant select on ingest.coverage to kestrel_web;
-- The job checks that every dashboard and map figure is present or has a stated reason.
grant select on ml.dashboard_panels, ml.dashboard_figures, ml.district_maps to kestrel_ingest;
