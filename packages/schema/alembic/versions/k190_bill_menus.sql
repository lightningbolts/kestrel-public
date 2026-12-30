-- Alembic revision k190_bill_menus: the bill list's sponsor and subject menus kept ahead of time
-- (K-190, decision 0275; see the .py file).

-- One row per legislature. Written only by kestrel_ml.dashboards as kestrel_ml, when it recounts
-- the legislature, in the same transaction as its ml.bill_counts rows.
create table ml.bill_menus (
  jurisdiction_id text primary key,              -- core.jurisdictions.id (no foreign key: ml rows are rebuilt from core)
  session_id uuid,                               -- the current session the subjects count, or null with none
  subjects jsonb not null default '[]',          -- [{"name", "bills"}], the most used subjects of that session, at most 60
  sponsors jsonb not null default '[]',          -- [{"id", "bills", "cosponsored"}], every person with a live sponsorship here
  counted_at timestamptz not null                -- when the counts were read
);

-- The same grants as schema.sql's "on all tables in schema ml", in the same order, so the schema
-- drift check sees identical ACLs.
revoke all on ml.bill_menus from kestrel_ml, kestrel_web;
grant select, insert, update, delete on ml.bill_menus to kestrel_ml;
grant select on ml.bill_menus to kestrel_web;
