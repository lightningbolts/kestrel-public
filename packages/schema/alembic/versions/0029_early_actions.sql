-- Alembic revision 0029: early floor results (K-151, decision 0152).
-- The foreign keys take a share row exclusive lock on core.bills, core.bill_actions,
-- ingest.raw_objects, and ingest.runs, which the ingest jobs write nearly all the time. Wait out
-- their transactions (decision 0063).
set local lock_timeout = '15min';
set local statement_timeout = '20min';

-- One floor result read from a faster source that is not the official record (K-151, decision
-- 0152): the Senate Periodical Press Gallery floor log, and later the House floor source (K-106).
-- Its alert says so. When the official action arrives it confirms the row (no second alert) or
-- corrects it (one correction alert). One row per bill, source, chamber, day, and kind of vote;
-- an edited post updates its row.
create table core.early_actions (
  id uuid primary key default uuid_v7(),
  bill_id uuid not null references core.bills on delete cascade,
  source text not null,                          -- 'us-senate-press'
  chamber_id text not null references core.chambers,
  acted_on date not null,                        -- in the chamber's own time zone (rule 7)
  family text not null check (family in ('final', 'cloture', 'cloture_proceed', 'proceed')),
  prevailed boolean not null,                    -- passed, adopted, agreed to, or invoked
  yeas integer,                                  -- null for a voice vote or unanimous consent
  nays integer,
  description text not null,                     -- the source's own line
  source_ref text not null,                      -- the source's id for the page: a post id
  status text not null default 'pending' check (status in ('pending', 'confirmed', 'corrected')),
  announced boolean not null default false,      -- an alert went out (never on a backfill run)
  official_action_id uuid references core.bill_actions on delete set null,
  raw_object_id bigint references ingest.raw_objects,
  first_run_id bigint references ingest.runs,
  last_run_id bigint references ingest.runs,
  detected_at timestamptz not null default now(),
  settled_at timestamptz,                        -- when the official action confirmed or corrected it
  unique (bill_id, chamber_id, acted_on, family, source)
);
create index early_actions_pending on core.early_actions (bill_id, acted_on) where status = 'pending';

-- The same grants as schema.sql's "on all tables in schema core", in the same order, so the
-- schema drift check sees identical ACLs (default privileges would list them in another order).
revoke all on core.early_actions from kestrel_normalizer, kestrel_ingest, kestrel_ml, kestrel_web;
grant select, insert, update, delete on core.early_actions to kestrel_normalizer;
grant select on core.early_actions to kestrel_ingest, kestrel_ml, kestrel_web;

-- Polled every 5 minutes; the Congress session row is always current, so the target always
-- applies (decision 0152).
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('us-senate-press', 'ocd-jurisdiction/country:us/government', interval '5 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;
