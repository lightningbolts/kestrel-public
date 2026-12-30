-- Alembic revision 0010: per-member activity for the people directory (K-50).
-- Written only by kestrel_ml.members as kestrel_ml; read by the web app (docs/decisions/0060).
-- The foreign keys lock core.people and core.person_roles, which the ingest jobs write, so wait
-- for their writers as decision 0063 says. The work itself is one empty table and its index.
set local lock_timeout = '15min';
set local statement_timeout = '20min';

create table ml.member_activity (
  person_id uuid primary key references core.people on delete cascade,
  listed_role_id uuid references core.person_roles on delete set null, -- the seat /people lists: the current one, else the last one
  current boolean not null,                      -- false when no seat is current
  sponsored integer not null,                    -- bills the person is prime sponsor of, every session
  cosponsored integer not null,                  -- bills the person cosponsors, every session
  last_sponsored_on date,                        -- the newest sponsorship, any session
  last_voted_on date,                            -- the newest recorded roll call, any session
  last_active_on date,                           -- the later of the two
  computed_at timestamptz not null
);
-- The former-member listing joins on it, and a deleted role finds its row by it.
create index member_activity_listed_role on ml.member_activity (listed_role_id);

-- The same grants as schema.sql's "on all tables in schema ml", in the same order, so the schema
-- drift check sees identical ACLs.
revoke all on ml.member_activity from kestrel_ml, kestrel_web;
grant select, insert, update, delete on ml.member_activity to kestrel_ml;
grant select on ml.member_activity to kestrel_web;
