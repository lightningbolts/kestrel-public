-- Alembic revision k475_dashboard_weeks: each legislature's bills and actions by week (K-475,
-- decision 0527; see the .py file).

-- Each legislature's bills and actions in each of the last 104 weeks, for each bill-type group
-- ("all" and the groups of K-453). A week is the Monday it starts, in the legislature's own dates
-- (rule 7). A week with nothing in it has no row. Written by kestrel_ml.dashboards with the
-- legislature's panels; the dashboards map adds up a From and To range in the browser.
create table ml.dashboard_weeks (
  scope text not null,                           -- the legislature, as in ml.dashboard_panels
  bill_type text not null check (bill_type in (
    'all', 'bills', 'resolutions', 'joint-resolutions', 'concurrent-resolutions',
    'simple-resolutions', 'memorials')),
  week date not null,                            -- the Monday the week starts
  introduced uuid[] not null,                    -- bills introduced that week
  enacted uuid[] not null,                       -- bills enacted that week
  acted uuid[] not null,                         -- bills with an action that week
  actions integer not null,                      -- actions that week
  -- The counts the map reads, written here so its read sums plain integers (rule 25).
  introduced_count integer not null,             -- cardinality(introduced)
  enacted_count integer not null,                -- cardinality(enacted)
  acted_count integer not null,                  -- cardinality(acted): distinct within this week only
  introduced_enacted integer not null,           -- bills introduced that week and enacted by the count
  computed_at timestamptz not null,
  primary key (scope, bill_type, week)
);
-- The map's series: every legislature's weeks for one bill-type group.
create index dashboard_weeks_type on ml.dashboard_weeks (bill_type, week);

-- The same grants as schema.sql's "on all tables in schema ml", in the same order, so the schema
-- drift check sees identical ACLs.
revoke all on ml.dashboard_weeks from kestrel_ml, kestrel_web;
grant select, insert, update, delete on ml.dashboard_weeks to kestrel_ml;
grant select on ml.dashboard_weeks to kestrel_web;
