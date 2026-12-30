-- Alembic revision k1033_topic_counts (K-1033, decision 0904).

-- Each fixed topic's bills in each legislature, counted ahead of time (K-1033, decision 0904):
-- removed bills and appointments left out, as the bill list leaves them out. Written only by
-- kestrel_ml.dashboards with the legislature's ml.bill_counts rows, in the same transaction. The
-- bill list sums `bills` for a topic's total, and reads a topic's first page only from the day its
-- newest bills start (`newest`), so the rows it shows are always live.
create table ml.bill_topic_counts (
  topic text not null,                           -- a value of BILL_TOPICS (apps/web/lib/bill-filters.ts)
  jurisdiction_id text not null,                 -- core.jurisdictions.id (no foreign key: ml rows are rebuilt from core)
  query text not null,                           -- the topic's words when counted; other words make the row unusable
  bills integer not null check (bills >= 0),     -- its live bills, appointments left out
  newest date[] not null,                        -- their latest last-action days, newest first, at most 64
  counted_at timestamptz not null,               -- when the count was read
  primary key (topic, jurisdiction_id)
);

-- The same grants as schema.sql's "on all tables in schema ml", in the same order, so the schema
-- drift check sees identical ACLs.
revoke all on ml.bill_topic_counts from kestrel_ml, kestrel_web;
grant select, insert, update, delete on ml.bill_topic_counts to kestrel_ml;
grant select on ml.bill_topic_counts to kestrel_web;
