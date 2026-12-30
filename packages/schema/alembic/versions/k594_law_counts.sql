-- Alembic revision k594_law_counts (K-594, decision 0622; see the .py file).

-- Each legislature's executive orders, hearings, and stored code, counted ahead of time for the
-- dashboards maps and tables (K-594, decision 0622). Written only by kestrel_ml.dashboards each
-- run, every row in one transaction. A null count means Kestrel stores no records of that kind
-- for the legislature (no data), never zero.
create table ml.law_counts (
  jurisdiction_id text primary key,              -- core.jurisdictions.id (no foreign key: ml rows are rebuilt from core)
  abbr text not null,                            -- 'wa', 'us'
  local_today date not null,                     -- the legislature's own date when counted (rule 7)
  session_start date,                            -- the current session's start: the "this session" window
  orders_total integer,                          -- every order stored; null: none stored
  orders_30d integer,                            -- signed in the 30 days through local_today
  orders_year integer,                           -- signed since 1 January of local_today's year
  newest_order_on date,                          -- the newest signed date stored
  orders_source jsonb,                           -- {"adapter", "asOf"}: the newest good read of the orders' source
  hearings_upcoming integer,                     -- not cancelled, from now through local_today + 13; null: no hearings stored
  hearings_held integer,                         -- not cancelled, from session_start until now
  signins integer,                               -- people signed in at those held hearings; null: no sign-in records stored
  hearings_source jsonb,
  code_sections integer,                         -- sections under every live title; null: no code stored
  code_changed integer,                          -- distinct cites the current session's bills change
  code_bills integer,                            -- the current session's bills that change a cite
  code_source jsonb,
  counted_at timestamptz not null                -- when the counts were read
);

-- The same grants as schema.sql's "on all tables in schema ml", in the same order, so the schema
-- drift check sees identical ACLs.
revoke all on ml.law_counts from kestrel_ml, kestrel_web;
grant select, insert, update, delete on ml.law_counts to kestrel_ml;
grant select on ml.law_counts to kestrel_web;
