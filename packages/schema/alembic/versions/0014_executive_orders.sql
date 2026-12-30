-- The foreign keys below take a share row exclusive lock on core.jurisdictions, ingest.raw_objects,
-- and ingest.runs, which the ingest jobs write nearly all the time. Wait out their transactions
-- (decision 0063).
set local lock_timeout = '15min';
set local statement_timeout = '20min';

-- Executive orders (K-60, decision 0071): one row per order, written by the normalizer from the
-- Federal Register (federal-register-eo) and the Washington Governor's table (wa-governor-eo).
-- changed_at moves only when content_hash changes (AGENTS.md rule 4). The hash covers every
-- column from number through full_text; text_fetched_at, the raw object, and the run do not.
create table core.executive_orders (
  id uuid primary key default uuid_v7(),
  jurisdiction_id text not null references core.jurisdictions,
  number text not null,                          -- '14438', '25-01', '06-05-43'
  title text not null,
  signed_on date not null,                       -- in the jurisdiction's zone (rule 7)
  issued_by text,                                -- 'Donald Trump', 'Bob Ferguson'
  status text not null check (status in ('in_effect', 'rescinded', 'expired', 'superseded')),
  source_status text,                            -- the source's words: 'Active - Supersedes 13-02'
  notes text,                                    -- Federal Register disposition notes, one per line
  published_on date,                             -- Federal Register publication date
  citation text,                                 -- '91 FR 68007'
  source_url text not null,                      -- the order's page or PDF on the official site
  text_url text,                                 -- where full_text is read from
  full_text text,                                -- null until read, or when the PDF is a scan
  text_fetched_at timestamptz,                   -- last read of text_url; null: due
  content_hash bytea not null,
  first_seen_at timestamptz not null default now(),
  changed_at timestamptz not null,
  raw_object_id bigint references ingest.raw_objects,
  last_run_id bigint references ingest.runs,
  unique (jurisdiction_id, number)
);
create index executive_orders_signed on core.executive_orders (jurisdiction_id, signed_on desc, number);
create index executive_orders_recent on core.executive_orders (signed_on desc, number);

-- The same grants as schema.sql's "on all tables in schema core", in the same order, so the
-- schema drift check sees identical ACLs (default privileges would list them in another order).
revoke all on core.executive_orders from kestrel_normalizer, kestrel_ingest, kestrel_ml, kestrel_web;
grant select, insert, update, delete on core.executive_orders to kestrel_normalizer;
grant select on core.executive_orders to kestrel_ingest, kestrel_ml, kestrel_web;

-- Both lists are read once a day; two days without a good run is late (decision 0071).
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('federal-register-eo', 'ocd-jurisdiction/country:us/government', interval '2 days', false),
  ('wa-governor-eo', 'ocd-jurisdiction/country:us/state:wa/government', interval '2 days', false)
on conflict (adapter, jurisdiction_id) do nothing;
