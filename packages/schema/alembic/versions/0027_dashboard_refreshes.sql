-- Alembic revision 0027: when each dashboard and district map was last counted (decision 0146).
-- Written only by kestrel_ml.dashboards as kestrel_ml. One empty table with no foreign keys, so
-- it locks nothing the ingest jobs write.
create table ml.dashboard_refreshes (
  scope text primary key,                        -- a jurisdiction abbreviation or a district map key, as in ml.dashboard_panels
  counted_for date not null,                     -- the day the count was for (the jurisdiction's own date)
  refreshed_at timestamptz not null              -- when the count began; a run finished after it may have changed the inputs
);

-- The same grants as schema.sql's "on all tables in schema ml", in the same order, so the schema
-- drift check sees identical ACLs.
revoke all on ml.dashboard_refreshes from kestrel_ml, kestrel_web;
grant select, insert, update, delete on ml.dashboard_refreshes to kestrel_ml;
grant select on ml.dashboard_refreshes to kestrel_web;
