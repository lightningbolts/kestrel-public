-- Alembic revision 0028: bill counts kept ahead of time, and an index for bill-number search
-- (decision 0148; see the .py file).
-- The normalizer writes core.bills all the time. Wait out its transactions, and leave time for
-- the wait plus one index build on about 500,000 rows (decision 0063).
set local lock_timeout = '15min';
set local statement_timeout = '30min';
-- A bill number typed into a search ("hb1000", "HB 1000") matches the identifier with its spaces
-- removed, in upper case.
create index bills_identifier_compact on core.bills (upper(replace(identifier, ' ', '')))
  where removed_at is null;

-- Each session's bills that are not removed, and the bill types they carry. Written only by
-- kestrel_ml.dashboards as kestrel_ml, when it recounts the session's legislature.
create table ml.bill_counts (
  session_id uuid primary key,                   -- core.sessions.id (no foreign key: ml rows are rebuilt from core)
  jurisdiction_id text not null,                 -- the session's legislature (core.jurisdictions.id)
  bills integer not null,                        -- bills in the session with removed_at null
  bill_types text[] not null,                    -- distinct classification values of those bills, sorted
  counted_at timestamptz not null                -- when the count was read
);
create index bill_counts_jurisdiction on ml.bill_counts (jurisdiction_id);

-- The same grants as schema.sql's "on all tables in schema ml", in the same order, so the schema
-- drift check sees identical ACLs.
revoke all on ml.bill_counts from kestrel_ml, kestrel_web;
grant select, insert, update, delete on ml.bill_counts to kestrel_ml;
grant select on ml.bill_counts to kestrel_web;
