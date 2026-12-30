-- Alembic revision k13_ingest_health: adapter health snapshot and alert incidents (K-13).
-- Written only by kestrel_ingest.health as kestrel_ingest. The web app reads adapter_health.

-- One row per adapter and jurisdiction, rewritten by each health check. The /health page shows
-- the rows of the latest check (checked_at = max). Public: no error text in this table.
create table ingest.adapter_health (
  adapter text not null,
  jurisdiction_id text not null default '',
  checked_at timestamptz not null,               -- when the health job computed this row
  target interval,                               -- ingest.freshness_targets; null when none
  in_session boolean not null,                   -- a core.sessions row of the jurisdiction is current
  last_success timestamptz,                      -- finished_at of the newest succeeded live run
  last_started timestamptz,                      -- started_at of the newest live run
  lag interval,                                  -- time past the target; null when not checked
  failed_runs_24h integer not null default 0,    -- failed or partial live runs in the last 24 hours
  recent_failures jsonb not null default '[]',   -- [{"started_at", "finished_at", "status"}], newest first, at most 10
  status text not null check (status in ('ok', 'stale', 'failing', 'out_of_session', 'no_target')),
  stale_checks smallint not null default 0,      -- checks in a row that found the adapter past its target
  primary key (adapter, jurisdiction_id)
);

-- One row per alert. Opened when an adapter misses its target at two checks in a row, or when its
-- last two finished live runs failed; closed when it recovers. `notices` records each notice
-- sent, keyed '<alert|recovery>:<channel>', so no notice repeats (spec section 12).
create table ingest.health_incidents (
  adapter text not null,
  jurisdiction_id text not null default '',
  opened_at timestamptz not null,
  reason text not null check (reason in ('stale', 'failing')),
  detail jsonb not null default '{}',            -- what the alert said: last success, target, lag, last error
  closed_at timestamptz,
  notices jsonb not null default '{}',           -- {"alert:email": "<time>", "recovery:ntfy": "<time>", ...}
  primary key (adapter, jurisdiction_id, opened_at)
);
create unique index health_incidents_open on ingest.health_incidents (adapter, jurisdiction_id)
  where closed_at is null;

-- The same grants as schema.sql's "on all tables in schema ingest", in the same order, so the
-- schema drift check sees identical ACLs.
revoke all on ingest.adapter_health, ingest.health_incidents from kestrel_ingest, kestrel_normalizer;
grant select, insert, update on ingest.adapter_health, ingest.health_incidents to kestrel_ingest, kestrel_normalizer;
grant select on ingest.adapter_health to kestrel_web;

-- Freshness targets (spec section 5; decisions 0014 and 0015). in_session_only targets apply
-- only while a core.sessions row of the jurisdiction has started and not ended.
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('wa-wslws', 'ocd-jurisdiction/country:us/state:wa/government', interval '5 minutes', true),
  ('govinfo-billstatus', 'ocd-jurisdiction/country:us/government', interval '30 minutes', true),
  ('us-votes', 'ocd-jurisdiction/country:us/government', interval '60 minutes', true),
  ('openstates', 'ocd-jurisdiction/country:us/state:or/government', interval '6 hours', true),
  ('bill-text', '', interval '30 minutes', false)
on conflict (adapter, jurisdiction_id) do nothing;
