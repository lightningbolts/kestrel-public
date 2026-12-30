-- Kestrel database schema, version 1
-- Source of truth for technical spec section 4. The migrations build the same database:
-- Alembic (packages/schema/alembic) for core, ingest, ml, roles, and grants, then Drizzle
-- (packages/schema/drizzle) for app. Every migration updates this file too, and CI compares a
-- database built from the migrations with one built from this file (make schema-drift).
-- `psql -f schema.sql` on an empty database must still succeed.
-- Target: Postgres 17 (Supabase). The file also loads on Postgres 16 for local tests.
--
-- Conventions
--   * Primary keys are uuid (v7, time-ordered) unless a table is a pure log, which uses bigint identity.
--   * Closed value sets are text with a CHECK constraint, not enum types, so a new value is a one-line migration.
--   * Legislative dates are `date` in the jurisdiction's own time zone. Only fetch, detection,
--     and user-action times are `timestamptz`.
--   * Every core row that came from a source carries raw_object_id and last_run_id.
--   * Rows a source stops publishing get removed_at, never a hard delete.
--   * Every app table carries workspace_id and has row-level security on.

------------------------------------------------------------------------------
-- 0. Extensions, schemas, roles, helpers
------------------------------------------------------------------------------

create extension if not exists pgcrypto;
create extension if not exists citext;
create extension if not exists pg_trgm;
create extension if not exists btree_gin;
create extension if not exists btree_gist;
create extension if not exists postgis;
create extension if not exists vector;
create schema if not exists partman;
create extension if not exists pg_partman schema partman;

create schema if not exists os;      -- Open States runner only (tables created by openstates-core)
create schema if not exists ingest;  -- ingestion workers
create schema if not exists core;    -- normalizer only
create schema if not exists app;     -- web app only
create schema if not exists ml;      -- ML and embedding jobs only

-- One login role per writer. Passwords are set by the host, never here.
do $$
begin
  if not exists (select from pg_roles where rolname = 'kestrel_scraper')    then create role kestrel_scraper login; end if;
  if not exists (select from pg_roles where rolname = 'kestrel_ingest')     then create role kestrel_ingest login; end if;
  if not exists (select from pg_roles where rolname = 'kestrel_normalizer') then create role kestrel_normalizer login; end if;
  if not exists (select from pg_roles where rolname = 'kestrel_ml')         then create role kestrel_ml login; end if;
  if not exists (select from pg_roles where rolname = 'kestrel_web')        then create role kestrel_web login; end if;
  if not exists (select from pg_roles where rolname = 'kestrel_billing')    then create role kestrel_billing login; end if;
end $$;

-- Supabase keeps pgcrypto in the extensions schema; only postgres has it on its search path.
-- A schema that does not exist (local Postgres keeps pgcrypto in public) is skipped.
-- docs/decisions/0030-extensions-search-path.md.
alter role kestrel_scraper    set search_path = "$user", public, extensions;
alter role kestrel_ingest     set search_path = "$user", public, extensions;
alter role kestrel_normalizer set search_path = "$user", public, extensions;
alter role kestrel_ml         set search_path = "$user", public, extensions;
alter role kestrel_web        set search_path = "$user", public, extensions;
alter role kestrel_billing    set search_path = "$user", public, extensions;
-- A web read is a short query: compiling one whose estimate crosses jit_above_cost took longer
-- than running it (K-437, decision 0495).
alter role kestrel_web        set jit = off;
-- A role skips a schema on its path that it has no usage on, and Supabase grants extensions only
-- to its own roles.
do $$
begin
  if exists (select from pg_namespace where nspname = 'extensions') then
    grant usage on schema extensions to kestrel_scraper, kestrel_ingest, kestrel_normalizer,
      kestrel_ml, kestrel_web, kestrel_billing;
  end if;
end $$;

-- Time-ordered uuid (RFC 9562 version 7). Postgres 18 adds uuidv7(); this keeps v16 working.
-- The random bytes come from the built-in gen_random_uuid(), so ids need no extension.
create or replace function public.uuid_v7() returns uuid
language plpgsql volatile as $$
declare
  ts bigint := floor(extract(epoch from clock_timestamp()) * 1000);
  b bytea := uuid_send(gen_random_uuid());
begin
  b := set_byte(b, 0, ((ts >> 40) & 255)::int);
  b := set_byte(b, 1, ((ts >> 32) & 255)::int);
  b := set_byte(b, 2, ((ts >> 24) & 255)::int);
  b := set_byte(b, 3, ((ts >> 16) & 255)::int);
  b := set_byte(b, 4, ((ts >> 8) & 255)::int);
  b := set_byte(b, 5, (ts & 255)::int);
  b := set_byte(b, 6, (get_byte(b, 6) & 15) | 112);   -- version 7
  b := set_byte(b, 8, (get_byte(b, 8) & 63) | 128);   -- variant 10
  return encode(b, 'hex')::uuid;
end $$;

------------------------------------------------------------------------------
-- 1. ingest: runs, raw payloads, cursors, job queue
------------------------------------------------------------------------------

create table ingest.runs (
  id bigint generated always as identity primary key,
  adapter text not null,                         -- 'wa-wslws', 'openstates', 'govinfo-billstatus', 'us-votes', ...
  jurisdiction_id text,                          -- null for multi-jurisdiction runs
  kind text not null check (kind in ('live', 'backfill', 'replay')),
  status text not null default 'running' check (status in ('running', 'succeeded', 'failed', 'partial')),
  started_at timestamptz not null default now(),
  finished_at timestamptz,
  counts jsonb not null default '{}',            -- {"fetched": n, "parsed": n, "events": n, ...}
  errors jsonb not null default '[]',
  code_version text not null,                    -- git sha of the worker
  host text,                                     -- the writer's host and process id (0110)
  pid integer
);
create index runs_adapter_started on ingest.runs (adapter, jurisdiction_id, started_at desc);
-- Latest live runs for each health check key (K-790, decision 0742).
create index runs_live_health on ingest.runs (adapter, (coalesce(jurisdiction_id, '')), started_at desc)
  where kind = 'live';
-- Its failure lookups (recent failures, last error) read only failed and partial runs (K-790).
create index runs_live_failures on ingest.runs (adapter, (coalesce(jurisdiction_id, '')), started_at desc)
  where kind = 'live' and status in ('failed', 'partial');
-- A legislature's newest finished live read, one entry per feed (latestRead; K-833, decision 0754).
create index runs_live_read on ingest.runs (adapter, jurisdiction_id, finished_at desc)
  where kind = 'live' and status in ('succeeded', 'partial') and finished_at is not null;
-- Latest qualifying bill fetch including first loads (0808).
create index runs_bill_fetch on ingest.runs (adapter, jurisdiction_id, finished_at desc)
  where (kind = 'live' or (kind = 'backfill' and adapter <> 'openstates'))
    and status in ('succeeded', 'partial') and finished_at is not null;
-- The bill list's source line: each adapter's latest succeeded run (decision 0390).
create index runs_succeeded_finished on ingest.runs (adapter, finished_at desc)
  where status = 'succeeded';
-- A row's source time: the adapter's newest succeeded run for one legislature or for none, each
-- the first entry of one index scan (K-430, decision 0500).
create index runs_succeeded_jurisdiction on ingest.runs (adapter, (coalesce(jurisdiction_id, '')), finished_at desc)
  where status = 'succeeded';
-- The runs that finished since a time, and the ones still going (finished_at null), for the ML
-- jobs' one read of what changed per run (K-708, decision 0689).
create index runs_finished on ingest.runs (finished_at);

create table ingest.raw_objects (
  id bigint generated always as identity primary key,
  run_id bigint not null references ingest.runs,
  source text not null,
  url text not null,
  fetched_at timestamptz not null default now(),
  http_status smallint,
  media_type text,
  bytes bigint not null,
  sha256 bytea not null,
  object_key text not null                       -- R2 key; identical payloads share one object
);
create index raw_objects_sha on ingest.raw_objects (sha256);
create index raw_objects_url on ingest.raw_objects (url, fetched_at desc);
create index raw_objects_billstatus_xml on ingest.raw_objects (id)
  where source = 'govinfo-billstatus' and http_status = 200;

create table ingest.cursors (
  adapter text not null,
  jurisdiction_id text not null default '',
  cursor jsonb not null,
  updated_at timestamptz not null default now(),
  primary key (adapter, jurisdiction_id)
);

create table ingest.freshness_targets (
  adapter text not null,
  jurisdiction_id text not null default '',
  target interval not null,                      -- section 5 freshness table
  in_session_only boolean not null default true,
  primary key (adapter, jurisdiction_id)
);

-- Freshness targets (spec section 5; decisions 0014 and 0015). in_session_only targets apply
-- only while a core.sessions row of the jurisdiction has started and not ended.
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('wa-wslws', 'ocd-jurisdiction/country:us/state:wa/government', interval '5 minutes', true),
  ('govinfo-billstatus', 'ocd-jurisdiction/country:us/government', interval '30 minutes', true),
  ('us-votes', 'ocd-jurisdiction/country:us/government', interval '15 minutes', true),
  ('openstates', 'ocd-jurisdiction/country:us/state:or/government', interval '6 hours', true),
  ('bill-text', '', interval '30 minutes', false),
  -- Executive orders (K-60, decision 0071): both lists are read once a day.
  ('federal-register-eo', 'ocd-jurisdiction/country:us/government', interval '2 days', false),
  ('wa-governor-eo', 'ocd-jurisdiction/country:us/state:wa/government', interval '2 days', false),
  -- Four more governor lists (K-169, decision 0596): read once a day, like Washington's.
  ('ne-governor-eo', 'ocd-jurisdiction/country:us/state:ne/government', interval '2 days', false),
  ('nj-governor-eo', 'ocd-jurisdiction/country:us/state:nj/government', interval '2 days', false),
  ('mt-governor-eo', 'ocd-jurisdiction/country:us/state:mt/government', interval '2 days', false),
  ('sd-governor-eo', 'ocd-jurisdiction/country:us/state:sd/government', interval '2 days', false),
  -- Five more governor lists (K-570, decision 0608): read once a day, like the others.
  ('ia-governor-eo', 'ocd-jurisdiction/country:us/state:ia/government', interval '2 days', false),
  ('la-governor-eo', 'ocd-jurisdiction/country:us/state:la/government', interval '2 days', false),
  ('md-governor-eo', 'ocd-jurisdiction/country:us/state:md/government', interval '2 days', false),
  ('nv-governor-eo', 'ocd-jurisdiction/country:us/state:nv/government', interval '2 days', false),
  ('nm-governor-eo', 'ocd-jurisdiction/country:us/state:nm/government', interval '2 days', false),
  -- Two more governor lists (K-569, decision 0607): read once a day, like Washington's.
  ('ct-governor-eo', 'ocd-jurisdiction/country:us/state:ct/government', interval '2 days', false),
  ('hi-governor-eo', 'ocd-jurisdiction/country:us/state:hi/government', interval '2 days', false),
  -- Five more governor lists (K-566, decision 0604): read once a day, like Washington's.
  ('az-governor-eo', 'ocd-jurisdiction/country:us/state:az/government', interval '2 days', false),
  ('de-governor-eo', 'ocd-jurisdiction/country:us/state:de/government', interval '2 days', false),
  ('fl-governor-eo', 'ocd-jurisdiction/country:us/state:fl/government', interval '2 days', false),
  ('ga-governor-eo', 'ocd-jurisdiction/country:us/state:ga/government', interval '2 days', false),
  ('mi-governor-eo', 'ocd-jurisdiction/country:us/state:mi/government', interval '2 days', false),
  -- Five more governor lists (K-568, decision 0606): read once a day, like Washington's.
  ('pr-governor-eo', 'ocd-jurisdiction/country:us/territory:pr/government', interval '2 days', false),
  ('al-governor-eo', 'ocd-jurisdiction/country:us/state:al/government', interval '2 days', false),
  ('ak-governor-eo', 'ocd-jurisdiction/country:us/state:ak/government', interval '2 days', false),
  ('ar-governor-eo', 'ocd-jurisdiction/country:us/state:ar/government', interval '2 days', false),
  ('ca-governor-eo', 'ocd-jurisdiction/country:us/state:ca/government', interval '2 days', false),
  -- Five more governor lists (K-567, decision 0605): read once a day, like the six above.
  ('mo-governor-eo', 'ocd-jurisdiction/country:us/state:mo/government', interval '2 days', false),
  ('ny-governor-eo', 'ocd-jurisdiction/country:us/state:ny/government', interval '2 days', false),
  ('nc-governor-eo', 'ocd-jurisdiction/country:us/state:nc/government', interval '2 days', false),
  ('va-governor-eo', 'ocd-jurisdiction/country:us/state:va/government', interval '2 days', false),
  ('wi-governor-eo', 'ocd-jurisdiction/country:us/state:wi/government', interval '2 days', false),
  -- Four more governor lists (K-571, decision 0609): read once a day, like the eleven above.
  ('sc-governor-eo', 'ocd-jurisdiction/country:us/state:sc/government', interval '2 days', false),
  ('ut-governor-eo', 'ocd-jurisdiction/country:us/state:ut/government', interval '2 days', false),
  ('vt-governor-eo', 'ocd-jurisdiction/country:us/state:vt/government', interval '2 days', false),
  ('wv-governor-eo', 'ocd-jurisdiction/country:us/state:wv/government', interval '2 days', false),
  -- The RCW from the Code Reviser (K-168, decision 0599): read once a week.
  ('wa-rcw', 'ocd-jurisdiction/country:us/state:wa/government', interval '8 days', false),
  -- The U.S. Code from the Office of the Law Revision Counsel (K-561, decision 0602): weekly.
  ('us-code', 'ocd-jurisdiction/country:us/government', interval '8 days', false),
  -- Washington fiscal notes (K-94, decision 0112): the OFM list is read once a day.
  ('wa-ofm-fiscal-notes', 'ocd-jurisdiction/country:us/state:wa/government', interval '2 days', false),
  -- The Senate press gallery floor log (K-151, decision 0152): polled every 5 minutes.
  ('us-senate-press', 'ocd-jurisdiction/country:us/government', interval '5 minutes', true),
  -- The House Clerk floor summary (K-106, decision 0153): a poller since K-762 (decision 0726),
  -- so its 15-second probe gives the speed and its target is 15 minutes.
  ('us-house-floor', 'ocd-jurisdiction/country:us/government', interval '15 minutes', true),
  -- The New York fast adapter (K-107, decision 0207): the Open Legislation update feed every 2 minutes.
  ('ny-nysenate', 'ocd-jurisdiction/country:us/state:ny/government', interval '5 minutes', true),
  -- Pennsylvania (K-108, decision 0225): the hourly Bill History XML, and the votes feeds and
  -- the House Daily Session Update polled every 5 minutes.
  ('pa-palegis', 'ocd-jurisdiction/country:us/state:pa/government', interval '1 hour', true),
  ('pa-palegis-votes', 'ocd-jurisdiction/country:us/state:pa/government', interval '5 minutes', true),
  -- California's pubinfo zips (K-109, decision 0160): the nightly incremental, read next morning.
  ('ca-leginfo', 'ocd-jurisdiction/country:us/state:ca/government', interval '1 day', true)
on conflict (adapter, jurisdiction_id) do nothing;
-- The Texas Legislature Online change list (K-110, decision 0230): rewritten about hourly.
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('tx-tlo', 'ocd-jurisdiction/country:us/state:tx/government', interval '1 hour', true),
  -- The Michigan fast adapter (K-111, decision 0161): billupdate.xml every 2 minutes in session.
  ('mi-legislature', 'ocd-jurisdiction/country:us/state:mi/government', interval '5 minutes', true),
  -- North Carolina's chamber action feeds (K-112, decision 0159): read every 2 minutes.
  ('nc-ncleg', 'ocd-jurisdiction/country:us/state:nc/government', interval '5 minutes', true),
  -- The House floor schedule and committee meetings (K-113, decision 0253): a poller since K-762
  -- (decision 0726), so its 15-second probe gives the speed and its target is 15 minutes; the
  -- safety sweep and the feeds' own 15-minute gate keep the rest fresh.
  ('us-schedules', 'ocd-jurisdiction/country:us/government', interval '15 minutes', true),
  -- The Ohio fast adapter (K-114, decision 0231): calendared and agenda bills every run.
  ('oh-solar', 'ocd-jurisdiction/country:us/state:oh/government', interval '5 minutes', true),
  -- The New Jersey text database (K-117, decision 0234): rebuilt hourly but probed as a poller
  -- since K-762 (decision 0726), so its target is 15 minutes.
  ('nj-njleg-bills', 'ocd-jurisdiction/country:us/state:nj/government', interval '15 minutes', true),
  -- The Maryland fast adapter (K-118, decision 0254): floor actions in 5 minutes in session.
  ('md-mgaleg', 'ocd-jurisdiction/country:us/state:md/government', interval '5 minutes', true),
  -- The Oregon fast adapter (K-119, decision 0235): the OLIS OData change lists, every 2 minutes.
  ('or-olis', 'ocd-jurisdiction/country:us/state:or/government', interval '5 minutes', true),
  -- The Alabama fast adapter (K-120, decision 0236): the ALISON change list every 2 minutes.
  ('al-alison', 'ocd-jurisdiction/country:us/state:al/government', interval '5 minutes', true),
  -- Massachusetts bill actions (K-121, decision 0237): calendared and agenda bills every run.
  ('ma-malegislature-bills', 'ocd-jurisdiction/country:us/state:ma/government', interval '5 minutes', true),
  -- Colorado (K-122, decision 0257): the bill search sorted by last action, every 2 minutes.
  ('co-leg', 'ocd-jurisdiction/country:us/state:co/government', interval '5 minutes', true),
  -- The Kansas fast adapter (K-123, decision 0166): the events list every 5 minutes.
  ('ks-kslegislature', 'ocd-jurisdiction/country:us/state:ks/government', interval '5 minutes', true),
  -- Mississippi bill status (K-124, decision 0165): the change list every 2 minutes.
  ('ms-billstatus', 'ocd-jurisdiction/country:us/state:ms/government', interval '5 minutes', true),
  -- The Kentucky Legislative Record (K-125, decision 0238): polled every 15 minutes.
  ('ky-lrc', 'ocd-jurisdiction/country:us/state:ky/government', interval '15 minutes', true),
  -- Missouri (K-126, decision 0255): the Senate's daily action list every 2 minutes.
  ('mo-legislature', 'ocd-jurisdiction/country:us/state:mo/government', interval '5 minutes', true),
  -- The Indiana fast adapter (K-127, decision 0163): every bill re-read within an hour.
  ('in-iga', 'ocd-jurisdiction/country:us/state:in/government', interval '1 hour', true),
  -- The Arizona fast adapter (K-488, decision 0540): the legservice BillsUpdated list every 5
  -- minutes in session.
  ('az-legservice', 'ocd-jurisdiction/country:us/state:az/government', interval '15 minutes', true),
  -- Florida (K-128, decision 0168): calendared bills every run, the rest through the citators.
  ('fl-flhouse', 'ocd-jurisdiction/country:us/state:fl/government', interval '30 minutes', true),
  -- The Wisconsin fast adapter (K-129, decision 0164): roll calls and the day's calendared and
  -- hearing bills every 5 minutes; other bills come round in about an hour.
  ('wi-legis', 'ocd-jurisdiction/country:us/state:wi/government', interval '5 minutes', true),
  -- Minnesota bill actions (K-130, decision 0239): the journals' bills, every 15 minutes.
  ('mn-revisor', 'ocd-jurisdiction/country:us/state:mn/government', interval '1 hour', true),
  -- The Iowa fast adapter (K-131, decision 0162): Session Daily every 5 minutes.
  ('ia-legis', 'ocd-jurisdiction/country:us/state:ia/government', interval '5 minutes', true),
  -- The Utah fast adapter (K-132, decision 0167): a watch set of bill JSON files every 5 minutes.
  ('ut-legislature', 'ocd-jurisdiction/country:us/state:ut/government', interval '5 minutes', true),
  -- South Carolina's status activity reports (K-133, decision 0170): read every 5 minutes.
  ('sc-statehouse', 'ocd-jurisdiction/country:us/state:sc/government', interval '10 minutes', true),
  -- The Louisiana fast adapter (K-134, decision 0191): a rotation of every bill page, each hour.
  ('la-legis', 'ocd-jurisdiction/country:us/state:la/government', interval '1 hour', true),
  -- The Nevada fast adapter (K-135, decision 0184): a walk through every NELIS bill overview.
  ('nv-nelis', 'ocd-jurisdiction/country:us/state:nv/government', interval '1 hour', true),
  -- The Alaska BASIS change list (K-136, decision 0240): read at every cron start in session.
  ('ak-basis', 'ocd-jurisdiction/country:us/state:ak/government', interval '5 minutes', true),
  -- The Wyoming fast adapter (K-137, decision 0172): the wyoleg OData change list, every 2 minutes.
  ('wy-wyoleg', 'ocd-jurisdiction/country:us/state:wy/government', interval '5 minutes', true),
  -- The New Hampshire dump (K-138, decision 0189): polled every 3 minutes in session.
  ('nh-gencourt', 'ocd-jurisdiction/country:us/state:nh/government', interval '5 minutes', true),
  -- The Maine Bill Tracker backend (K-139, decision 0171): Stamp and Rollcall since their IDs.
  ('me-legislature', 'ocd-jurisdiction/country:us/state:me/government', interval '5 minutes', true),
  -- Arkansas bill actions (K-140, decision 0258): the day's Recent Activities list every 5 minutes.
  ('ar-arkleg-bills', 'ocd-jurisdiction/country:us/state:ar/government', interval '15 minutes', true),
  -- The Montana fast adapter (K-141, decision 0241): polled every 5 minutes in session.
  ('mt-legmt', 'ocd-jurisdiction/country:us/state:mt/government', interval '15 minutes', true),
  -- South Dakota's BillStatus payload (K-142, decision 0149): polled every 5 minutes.
  ('sd-legislature', 'ocd-jurisdiction/country:us/state:sd/government', interval '5 minutes', true),
  -- The Delaware stage feeds and Daily Records (K-143, decision 0186): polled every 5 minutes.
  ('de-legis', 'ocd-jurisdiction/country:us/state:de/government', interval '5 minutes', true),
  -- North Dakota's bills.json and roll_call.json (K-144, decision 0242): polled every 5 minutes.
  ('nd-legis', 'ocd-jurisdiction/country:us/state:nd/government', interval '5 minutes', true),
  -- The Hawaii fast adapter (K-145, decision 0173): the six status reports, every 5 minutes.
  ('hi-capitol', 'ocd-jurisdiction/country:us/state:hi/government', interval '10 minutes', true),
  -- Connecticut (K-146, decision 0259): the General Assembly's FTP files, rewritten hourly.
  ('ct-cga', 'ocd-jurisdiction/country:us/state:ct/government', interval '1 hour', true),
  -- The New Mexico Legislation Listing (K-147, decision 0382): posted every 15 minutes.
  ('nm-nmlegis', 'ocd-jurisdiction/country:us/state:nm/government', interval '30 minutes', true),
  -- The Nebraska Legislature (K-148, decision 0261): the agenda's bills every few minutes.
  ('ne-legislature', 'ocd-jurisdiction/country:us/state:ne/government', interval '15 minutes', true),
  -- Puerto Rico's SUTRA (K-150): the event-date list every 5 minutes.
  ('pr-sutra', 'ocd-jurisdiction/country:us/territory:pr/government', interval '15 minutes', true),
  -- The Senate LIS floor activity file (K-151, decision 0244): posted the next morning, but a
  -- poller since K-762 (decision 0726), so its target is 15 minutes in session.
  ('us-senate-floor', 'ocd-jurisdiction/country:us/government', interval '15 minutes', true),
  -- Oklahoma House floor votes (K-152, decision 0178): the vote list is polled every 5 minutes.
  ('ok-okhouse', 'ocd-jurisdiction/country:us/state:ok/government', interval '5 minutes', true),
  -- Rhode Island roll calls and text versions (K-153, decision 0187): polled every 5 minutes.
  ('ri-rilegislature', 'ocd-jurisdiction/country:us/state:ri/government', interval '15 minutes', true),
  -- Illinois (K-154, decision 0188): the Status of Bills report every 15 minutes, changed bills
  -- at the 10-second Crawl-delay.
  ('il-ilga', 'ocd-jurisdiction/country:us/state:il/government', interval '2 hours', true),
  -- The Idaho status list (K-155, decision 0245): read every 15 minutes in session.
  ('id-legislature', 'ocd-jurisdiction/country:us/state:id/government', interval '15 minutes', true),
  -- Vermont milestones (K-156, decision 0246): the Bills Passed lists, read every 10 minutes.
  ('vt-legislature-milestones', 'ocd-jurisdiction/country:us/state:vt/government', interval '30 minutes', true),
  -- The Virginia LIS hub (K-116, decision 0233): pushed events, committed within a minute.
  ('va-lis', 'ocd-jurisdiction/country:us/state:va/government', interval '5 minutes', true),
  -- The Georgia site API (K-115, decision 0309): vote lists every 2 minutes, bills every 6.
  ('ga-legis', 'ocd-jurisdiction/country:us/state:ga/government', interval '10 minutes', true),
  -- Bill data per jurisdiction (K-222, decision 0303): some bill source fetched from the
  -- legislature within 2 days, in session or not; the health check also flags a jurisdiction
  -- in session whose newest action on or before today is more than 14 days old.
  ('bill-data', 'ocd-jurisdiction/country:us/district:dc/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:ak/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:al/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:ar/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:az/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:ca/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:co/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:ct/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:de/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:fl/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:ga/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:hi/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:ia/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:id/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:il/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:in/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:ks/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:ky/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:la/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:ma/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:md/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:me/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:mi/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:mn/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:mo/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:ms/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:mt/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:nc/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:nd/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:ne/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:nh/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:nj/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:nm/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:nv/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:ny/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:oh/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:ok/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:or/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:pa/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:ri/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:sc/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:sd/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:tn/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:tx/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:ut/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:va/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:vt/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:wa/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:wi/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:wv/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/state:wy/government', interval '2 days', false),
  ('bill-data', 'ocd-jurisdiction/country:us/territory:pr/government', interval '2 days', false)
on conflict (adapter, jurisdiction_id) do nothing;
-- The hearings-only fast adapters for West Virginia and DC (K-516, decision 0566). Open States
-- owns their bills; cron starts each every 15 minutes in session and every 30 between sessions.
insert into ingest.freshness_targets (adapter, jurisdiction_id, target, in_session_only) values
  ('wv-wvlegis', 'ocd-jurisdiction/country:us/state:wv/government', interval '15 minutes', true),
  ('dc-council', 'ocd-jurisdiction/country:us/district:dc/government', interval '15 minutes', true)
on conflict (adapter, jurisdiction_id) do nothing;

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
  reason text not null check (reason in ('stale', 'failing', 'outage')),
  detail jsonb not null default '{}',            -- what the alert said: last success, target, lag, last error
  closed_at timestamptz,
  notices jsonb not null default '{}',           -- {"alert:email": "<time>", "recovery:ntfy": "<time>", ...}
  primary key (adapter, jurisdiction_id, opened_at)
);
create unique index health_incidents_open on ingest.health_incidents (adapter, jurisdiction_id)
  where closed_at is null;

-- The coverage grid (K-175, docs/decisions/0265-coverage-grid.md): one row per jurisdiction,
-- chamber, and measure, written each night by kestrel_ingest.coverage on the worker (rule 24).
-- A cell below its expected value needs a reason (an accepted gap in the capability registry, or
-- one the data states, such as no session in progress); one without a reason, or one that fell
-- since the last run, opens an ingest.coverage_incidents row and alerts the health channels.
create table ingest.coverage (
  jurisdiction_id text not null,                 -- core.jurisdictions.id (no foreign key: rebuilt from core each night)
  chamber_id text not null default '',           -- '' for a measure of the whole jurisdiction
  measure text not null check (measure in (
    'bills', 'versions_text', 'actions', 'sponsors_linked', 'roll_calls', 'casts_linked',
    'committees', 'committees_with_members', 'seats_sitting', 'district_seats',
    'days_since_action', 'days_since_vote', 'panel', 'map_mode', 'score')),
  item text not null default '',                 -- the panel, map mode, or score a figure measure checks
  session_id uuid,                               -- the session measured (core.sessions.id; ingest rows are rebuilt from core)
  value double precision,                        -- null when there is nothing to measure
  expected double precision,                     -- the value the cell must reach (at most, for the days measures)
  status text not null check (status in ('ok', 'gap', 'missing')),  -- gap: short with a reason; missing: short with none
  reason text,                                   -- why the cell is short, when status is 'gap'
  detail jsonb not null default '{}',            -- the counts behind the value
  previous_value double precision,               -- the value at the last run
  measured_at timestamptz not null,
  primary key (jurisdiction_id, chamber_id, measure, item)
);

-- One row per coverage alert: a cell short with no reason ('missing'), or one that fell since the
-- last run ('drop'). Closed when the cell is no longer missing, or a drop when the value is back.
create table ingest.coverage_incidents (
  jurisdiction_id text not null,
  chamber_id text not null default '',
  measure text not null,
  item text not null default '',
  opened_at timestamptz not null,
  reason text not null check (reason in ('missing', 'drop')),
  detail jsonb not null default '{}',            -- the value, the expected value, the value before a drop
  closed_at timestamptz,
  notices jsonb not null default '{}',           -- {"alert:email": "<time>", "recovery:ntfy": "<time>", ...}
  primary key (jurisdiction_id, chamber_id, measure, item, reason, opened_at)
);
create unique index coverage_incidents_open on ingest.coverage_incidents
  (jurisdiction_id, chamber_id, measure, item, reason) where closed_at is null;

-- Shared work queue. The normalizer and the web app (report jobs) may insert. Workers claim with
-- SELECT ... FOR UPDATE SKIP LOCKED.
create table ingest.jobs (
  id bigint generated always as identity primary key,
  kind text not null,                            -- 'fetch_text', 'summarize', 'match_event', 'render_report', ...
  payload jsonb not null,
  dedupe_key text,                               -- optional; one open job per key
  status text not null default 'pending' check (status in ('pending', 'running', 'done', 'failed', 'dead')),
  priority smallint not null default 5,          -- 1 = first
  run_after timestamptz not null default now(),
  attempts smallint not null default 0,
  max_attempts smallint not null default 6,
  locked_by text,
  locked_at timestamptz,
  last_error text,
  created_at timestamptz not null default now(),
  finished_at timestamptz,
  host text                                      -- fetch_text: its version's URL host (decision 0093)
);
-- The plain claim: the first due job of each kind, and the running jobs whose lease ran out
-- (migration 0026).
create index jobs_kind_claim on ingest.jobs (kind, priority, run_after, id)
  where status = 'pending';
create index jobs_running_lease on ingest.jobs (locked_at) where status = 'running';
-- The next job for one host, so a worker takes a job whose host is free, and the next job with no
-- host, which a free host's job may not jump (decision 0093).
create index jobs_host_claim on ingest.jobs (host, priority, run_after, id)
  where status = 'pending' and host is not null;
create index jobs_hostless_claim on ingest.jobs (kind, priority, run_after)
  where status = 'pending' and host is null;
create unique index jobs_open_dedupe on ingest.jobs (kind, dedupe_key)
  where dedupe_key is not null and status in ('pending', 'running');
-- A version's dead text job, found by its key: a reader's request for it is unavailable, not
-- queued again (decision 0221).
create index jobs_dead_dedupe on ingest.jobs (kind, dedupe_key)
  where dedupe_key is not null and status = 'dead';
-- K-753: open text jobs a host, for the text backlog's per-host cap (decision 0720).
create index jobs_open_text_host on ingest.jobs (host)
  where kind = 'fetch_text' and status in ('pending', 'running') and host is not null;
-- A reader's diff_versions job in any status, which keeps its diff when a text publish drops the
-- diffs of pairs that are no longer neighbours (K-300, decision 0375).
create index jobs_diff_versions on ingest.jobs (dedupe_key) where kind = 'diff_versions';
-- Each user's comparison requests in the last day (K-58, the per-user daily limit, rule 18).
create index jobs_compare_requests on ingest.jobs ((payload ->> 'requested_by'), created_at)
  where kind = 'compare_bills';
-- California's daily adapter (K-109, decision 0160): one bill's pubinfo rows (BILL_TBL, its
-- history, versions, authors, roll calls, member votes and hearings) as the latest zip left them,
-- so a nightly incremental (only the rows that changed) rebuilds the bill's whole snapshot. Only
-- the ca-leginfo runner writes these two tables.
create table ingest.ca_pubinfo_bills (
  bill_id text primary key,                      -- pubinfo BILL_ID: '202520260SB16'
  session_year text not null,                    -- '20252026'
  doc jsonb not null,
  updated_at timestamptz not null default now()
);

-- The pubinfo lookup rows the bills point at: motions, committees and floors, hearing agendas.
create table ingest.ca_pubinfo_codes (
  kind text not null check (kind in ('motion', 'location', 'agenda')),
  code text not null,                            -- '147775', '20252026/CS61', 'CS61/2025-05-12'
  value jsonb not null,
  primary key (kind, code)
);

-- The next free request slot for each host, shared by every machine that fetches, so the worker
-- server and the archbox together send at most one request per second to a host (rule 12,
-- decision 0079).
create table ingest.host_pacing (
  host text primary key,
  next_at timestamptz not null
);

-- Each bulk text file's listed time and size when a bulk text runner last read it (Texas FTP,
-- Illinois file repository), so a run fetches only files that changed (rule 4, decision 0323).
create table ingest.bulk_text_files (
  source text not null,                          -- 'tx-tlo-text', 'il-ilga-text'
  path text not null,                            -- the file's URL at the source
  marker text not null,                          -- its listed time and size when last read
  seen_at timestamptz not null default now(),
  primary key (source, path)
);
-- A prefix of paths as one index range, in byte order (text.bulk.SEEN_RANGE, K-706).
create index bulk_text_files_path_c on ingest.bulk_text_files (source, path collate "C");

-- The versions each code's statute links were last built from, and what from (K-1050, decision
-- 0917). A live version whose row is missing or differs is read again by the links pass.
create table ingest.statute_link_versions (
  jurisdiction_id text not null,
  version_id uuid not null,
  bill_id uuid not null,
  text_sha256 bytea,
  sections_rev integer not null,
  finder text not null,
  read_at timestamptz not null default now(),
  primary key (jurisdiction_id, version_id)
);

-- urlsplit(url).hostname in SQL: lower case, with no user, password, or port, and a retired host
-- mapped to the one the fetcher calls (MOVED_HOSTS in text/fetch.py), so pacing rows match
-- (decision 0093).
create function ingest.url_host(url text) returns text
language sql immutable as $$
  select case h when 'beta.ilga.gov' then 'www.ilga.gov' else h end
  from lower(substring(url from '^[A-Za-z][A-Za-z0-9+.-]*://(?:[^/?#@]*@)?([^/?#:]+)')) as h
$$;

-- Fills a new fetch_text job's host from its version's URL (core.bill_versions is read when the
-- trigger fires, so it may be created later in this file).
create function ingest.job_host() returns trigger
language plpgsql as $$
begin
  if new.host is null and new.payload ->> 'version_id'
      ~ '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$' then
    select ingest.url_host(v.url) into new.host
      from core.bill_versions v where v.id = (new.payload ->> 'version_id')::uuid;
  end if;
  return new;
end
$$;
create trigger jobs_host before insert on ingest.jobs
  for each row when (new.kind = 'fetch_text') execute function ingest.job_host();

-- The Alembic revisions this database records, so a worker job refuses to start while the
-- database is behind its code (K-252, decision 0328). public.alembic_version belongs to the
-- migration owner and the worker roles cannot read it, so this runs as the owner. It reads the
-- table only when it exists (a database built from this file alone has none).
create function ingest.schema_revision() returns text[]
language plpgsql stable security definer set search_path = pg_catalog, pg_temp as $$
declare
  found text[];
begin
  if to_regclass('public.alembic_version') is null then
    return '{}'::text[];
  end if;
  execute 'select coalesce(array_agg(version_num::text), ''{}'') from public.alembic_version'
    into found;
  return found;
end
$$;

------------------------------------------------------------------------------
-- 2. core: jurisdictions, sessions, chambers, districts
------------------------------------------------------------------------------

create table core.jurisdictions (
  id text primary key,                           -- 'ocd-jurisdiction/country:us/state:wa/government'
  kind text not null check (kind in ('federal', 'state', 'territory', 'district', 'county', 'city')),
  name text not null,
  abbr text not null,                            -- 'wa', 'us'
  fips text,
  timezone text not null,                        -- 'America/Los_Angeles'; legislative dates use this zone
  legislature_name text not null,
  live_since date                                -- null until the state's live scrapers are on (section 19)
);
-- Abbreviations are unique among states, territories, and the federal level only; county names repeat.
create unique index jurisdictions_abbr on core.jurisdictions (abbr, kind) where kind in ('federal', 'state', 'territory', 'district');

create table core.chambers (
  id text primary key,                           -- 'wa-lower', 'wa-upper', 'ne-legislature', 'us-lower'
  jurisdiction_id text not null references core.jurisdictions,
  kind text not null check (kind in ('lower', 'upper', 'unicameral', 'joint')),
  name text not null,                            -- 'House of Representatives'
  member_title text not null,                    -- 'Representative', 'Senator'
  seats smallint,
  term_years smallint,
  unique (jurisdiction_id, kind)
);

create table core.sessions (
  id uuid primary key default uuid_v7(),
  jurisdiction_id text not null references core.jurisdictions,
  parent_id uuid references core.sessions,       -- a special session points to its two-year session
  identifier text not null,                      -- '2025-2026', '2025-1st-special', '119'
  name text not null,
  kind text not null check (kind in ('biennium', 'regular', 'special', 'congress')),
  bill_numbering boolean not null,               -- true when bill numbers are unique within this session
  start_date date,
  end_date date,
  unique (jurisdiction_id, identifier)
);

create table core.session_cutoffs (
  id uuid primary key default uuid_v7(),
  session_id uuid not null references core.sessions,
  kind text not null check (kind in (
    'policy_committee_origin', 'fiscal_committee_origin', 'floor_origin',
    'policy_committee_opposite', 'fiscal_committee_opposite', 'floor_opposite',
    'concurrence', 'sine_die', 'other')),
  chamber_id text references core.chambers,      -- null when it applies to both chambers
  cutoff_on date not null,
  label text not null,                           -- the legislature's own wording
  exempt_note text,                              -- for example, bills necessary to implement the budget
  source_url text not null,
  unique (session_id, kind, chamber_id)
);

-- Census TIGER shapes, one row per district per redistricting plan.
create table core.districts (
  id uuid primary key default uuid_v7(),
  chamber_id text not null references core.chambers,
  plan_year smallint not null,                   -- year the map took effect, for example 2022
  valid_from date not null,
  valid_to date,                                 -- null = current map
  code text not null,                            -- '43', 'AL' for an at-large seat
  name text not null,
  seats smallint not null default 1,
  geoid text,                                    -- TIGER GEOID
  geom geography(MultiPolygon, 4326) not null,
  centroid geography(Point, 4326) not null,
  population integer,                           -- 2020 Census count (decision 0084)
  population_raw_object_id bigint references ingest.raw_objects,
  population_estimate integer,                  -- Census Vintage 2025 estimate, displayed (0084)
  population_estimate_date date,                -- the estimate's date, 2025-07-01
  population_estimate_raw_object_id bigint references ingest.raw_objects,
  kind text not null default 'base' check (kind in ('base', 'floterial')),  -- 'floterial': a New Hampshire House district that overlaps base districts and elects its own members (K-606)
  unique (chamber_id, plan_year, code)
);
create index districts_geom on core.districts using gist (geom);

-- Tile position for the district map (section 15), one per district per layout.
create table core.district_tiles (
  district_id uuid primary key references core.districts on delete cascade,
  col smallint not null,
  row smallint not null,
  checked_by text,                               -- the person who reviewed the layout
  checked_at timestamptz
);

------------------------------------------------------------------------------
-- 3. core: people, roles, committees
------------------------------------------------------------------------------

create table core.people (
  id uuid primary key default uuid_v7(),
  ocd_person_id text unique,
  bioguide_id text unique,
  full_name text not null,
  given_name text,
  family_name text,
  sort_name text not null,
  image_url text,
  contact jsonb not null default '{}',           -- offices, phones, emails as published
  links jsonb not null default '[]',
  first_session_id uuid references core.sessions, -- for tenure in the seat chart
  raw_object_id bigint references ingest.raw_objects,
  last_run_id bigint references ingest.runs,
  updated_at timestamptz not null default now(),
  merged_into uuid references core.people on delete set null  -- the surviving profile, on a merged one the repair kept (decision 0107)
);
create index people_name_trgm on core.people using gin (full_name gin_trgm_ops);

-- A source's own id for a person, such as the WSLWS MemberId that every Washington roll call
-- carries. The normalizer links casts to people through it.
create table core.person_source_ids (
  source text not null,                          -- 'wa-wslws'
  source_id text not null,                       -- '31526'
  person_id uuid not null references core.people on delete cascade,
  primary key (source, source_id)
);
create index person_source_ids_person on core.person_source_ids (person_id);

-- The other full names the people source gives for a person (K-302, decision 0377): each
-- openstates/people other_names entry with a first name of two or more letters, and the name a
-- profile URL on Ballotpedia or the legislature's own site spells ("Rafael Santos Ortiz" for
-- Rafy Santos). The people import replaces a person's rows on each run; the sponsor and cast
-- matcher reads their first names.
create table core.person_other_names (
  person_id uuid not null references core.people on delete cascade,
  name text not null,
  source text not null check (source in ('other_names', 'profile_url')),
  primary key (person_id, name)
);

-- One row per stretch of service. Party switches and new districts start a new row.
create table core.person_roles (
  id uuid primary key default uuid_v7(),
  person_id uuid not null references core.people,
  chamber_id text not null references core.chambers,
  district_id uuid references core.districts,
  seat_label text,                               -- 'Position 1' for a Washington House seat
  party text not null,                           -- 'Democratic', 'Republican', 'Independent', ...
  title text,                                    -- 'Majority Leader'
  start_date date not null,
  end_date date,
  end_reason text check (end_reason in ('term_end', 'resigned', 'died', 'appointed_elsewhere', 'expelled', 'party_change', 'redistricting', 'other')),
  source text check (source in ('wa-wslws')),   -- null: a people import, which replaces its own roles only (decision 0107)
  voting boolean not null default true,          -- false: a delegate, resident commissioner, or tribal seat with no floor vote (decision 0263)
  start_known boolean not null default true,     -- false: the source gave no start date and the people import set one (decision 0334)
  exclude using gist (person_id with =, chamber_id with =, daterange(start_date, end_date, '[)') with &&)
);
create index person_roles_current on core.person_roles (chamber_id, district_id) where end_date is null;
-- A district's roles: whether a district no cast is placed on was vacant on the vote date (K-233).
create index person_roles_district on core.person_roles (district_id);
-- A chamber's roles by start date: the sitting U.S. senators on the national dashboard (K-188).
create index person_roles_chamber_start on core.person_roles (chamber_id, start_date);
-- A person's roles in one chamber by start: the role on a vote's date (K-225).
create index person_roles_person_chamber on core.person_roles (person_id, chamber_id, start_date);

create table core.committees (
  id uuid primary key default uuid_v7(),
  jurisdiction_id text not null references core.jurisdictions,
  chamber_id text references core.chambers,      -- null for a joint committee
  parent_id uuid references core.committees,     -- subcommittees
  name text not null,
  short_name text,
  kind text not null default 'other' check (kind in ('policy', 'fiscal', 'rules', 'other')),
  classification text not null default 'committee' check (classification in ('committee', 'subcommittee', 'joint', 'select', 'conference')),
  active boolean not null default true,
  source_key text unique,
  raw_object_id bigint references ingest.raw_objects,
  last_run_id bigint references ingest.runs
);
-- Global search matches committee names with ILIKE and word similarity (decision 0041).
create index committees_name_trgm on core.committees using gin (name gin_trgm_ops);
-- A jurisdiction's committees, read for every bill's committee resolution (K-791, decision 0743).
create index committees_jurisdiction on core.committees (jurisdiction_id);

create table core.committee_members (
  id uuid primary key default uuid_v7(),
  committee_id uuid not null references core.committees,
  person_id uuid not null references core.people,
  session_id uuid not null references core.sessions,
  role text not null default 'member' check (role in ('chair', 'vice_chair', 'ranking', 'assistant_ranking', 'member')),
  start_date date,
  end_date date,
  unique (committee_id, person_id, session_id, role)
);
create index committee_members_person on core.committee_members (person_id, session_id);

------------------------------------------------------------------------------
-- 4. core: bills and their children
------------------------------------------------------------------------------

-- The subjects as one string for the search vector. array_to_string is only stable, so a
-- generated column needs this immutable wrapper; on text[] its result never depends on a setting.
create function core.subjects_text(subjects text[]) returns text
  language sql immutable parallel safe
  return array_to_string(subjects, ' ');

create table core.bills (
  id uuid primary key default uuid_v7(),
  jurisdiction_id text not null references core.jurisdictions,
  session_id uuid not null references core.sessions,   -- the numbering session (biennium or Congress)
  origin_chamber_id text references core.chambers,
  bill_type text not null,                       -- 'HB', 'SB', 'HJM', 'HJR', 'HCR', 'HR', 'S', 'HJRES', ...
  base_number integer not null,                  -- 1234; Washington S/E/2S prefixes are not part of identity
  identifier text not null,                      -- display form: 'HB 1234'
  title text not null,
  short_title text,
  description text,
  classification text[] not null default '{}',   -- Open Civic Data: 'bill', 'resolution', 'joint resolution', ...
  subjects text[] not null default '{}',         -- as the source publishes them; topics live in core.bill_topics
  stage text not null check (stage in (
    'introduced', 'in_committee', 'passed_committee', 'passed_origin', 'in_second_chamber',
    'passed_both', 'to_executive', 'enacted', 'vetoed', 'dead')),
  introduced_on date,
  last_action_on date,
  executive_action text check (executive_action in ('signed', 'partial_veto', 'vetoed', 'without_signature', 'veto_overridden')),
  enacted_on date,
  effective_on date,
  session_law_cite text,                         -- 'Chapter 123, Laws of 2027'
  content_hash bytea not null,                   -- SHA-256 of the normalized snapshot (section 5)
  first_seen_at timestamptz not null default now(),
  changed_at timestamptz not null,               -- moves only when content_hash changes
  removed_at timestamptz,                        -- the source stopped publishing the bill
  raw_object_id bigint references ingest.raw_objects,
  last_run_id bigint references ingest.runs,
  search tsvector generated always as (
    setweight(to_tsvector('english', identifier), 'A') ||
    setweight(to_tsvector('english', title), 'B') ||
    setweight(to_tsvector('english', coalesce(description, '')), 'C') ||
    setweight(to_tsvector('english', core.subjects_text(subjects)), 'C')) stored,
  unique (session_id, bill_type, base_number)
);
create index bills_search on core.bills using gin (search);
create index bills_jur_stage on core.bills (jurisdiction_id, session_id, stage);
create index bills_last_action on core.bills (jurisdiction_id, last_action_on desc);
create index bills_title_trgm on core.bills using gin (title gin_trgm_ops);
-- A bill number typed into a search matches the identifier with its spaces removed, in upper
-- case (decision 0148).
create index bills_identifier_compact on core.bills (upper(replace(identifier, ' ', '')))
  where removed_at is null;
-- The planner reads no expression statistics from a partial index, so the same expression keeps
-- its own, or a bill-number search guesses thousands of matches and reads every bill (decision 0154).
create statistics core.bills_identifier_compact_stats on (upper(replace(identifier, ' ', '')))
  from core.bills;
-- The public bill list (K-31): one index per order, for every legislature and for one, each
-- ending in the id so a keyset page starts at its cursor; and the subject filter.
create index bills_list_latest on core.bills
  ((coalesce(last_action_on, '-infinity'::date)) desc, identifier, id) where removed_at is null;
create index bills_list_latest_jur on core.bills
  (jurisdiction_id, (coalesce(last_action_on, '-infinity'::date)) desc, identifier, id) where removed_at is null;
create index bills_list_introduced on core.bills
  ((coalesce(introduced_on, '-infinity'::date)) desc, identifier, id) where removed_at is null;
create index bills_list_introduced_jur on core.bills
  (jurisdiction_id, (coalesce(introduced_on, '-infinity'::date)) desc, identifier, id) where removed_at is null;
create index bills_list_number on core.bills (jurisdiction_id, bill_type, base_number, id) where removed_at is null;
-- K-49: the oldest-first date orders (a missing date sorts last both ways), the title orders (Z to
-- A reads the same index backward), and every order for one session.
create index bills_list_earliest on core.bills
  ((coalesce(last_action_on, 'infinity'::date)), identifier, id) where removed_at is null;
create index bills_list_earliest_jur on core.bills
  (jurisdiction_id, (coalesce(last_action_on, 'infinity'::date)), identifier, id) where removed_at is null;
create index bills_list_oldest on core.bills
  ((coalesce(introduced_on, 'infinity'::date)), identifier, id) where removed_at is null;
create index bills_list_oldest_jur on core.bills
  (jurisdiction_id, (coalesce(introduced_on, 'infinity'::date)), identifier, id) where removed_at is null;
create index bills_list_title on core.bills
  ((left(coalesce(short_title, title), 200)), id) where removed_at is null;
create index bills_list_title_jur on core.bills
  (jurisdiction_id, (left(coalesce(short_title, title), 200)), id) where removed_at is null;
create index bills_list_latest_session on core.bills
  (session_id, (coalesce(last_action_on, '-infinity'::date)) desc, identifier, id) where removed_at is null;
create index bills_list_earliest_session on core.bills
  (session_id, (coalesce(last_action_on, 'infinity'::date)), identifier, id) where removed_at is null;
create index bills_list_introduced_session on core.bills
  (session_id, (coalesce(introduced_on, '-infinity'::date)) desc, identifier, id) where removed_at is null;
create index bills_list_oldest_session on core.bills
  (session_id, (coalesce(introduced_on, 'infinity'::date)), identifier, id) where removed_at is null;
create index bills_list_title_session on core.bills
  (session_id, (left(coalesce(short_title, title), 200)), id) where removed_at is null;
create index bills_list_number_session on core.bills (session_id, bill_type, base_number, id) where removed_at is null;
create index bills_subjects on core.bills using gin (subjects);
create index bills_classification on core.bills using gin (classification);
-- A bill number in a search matches the key in every session and state (decision 0041).
create index bills_base_number on core.bills (base_number);
-- The bill list's chamber filter, counted from the index alone (decision 0390).
-- The chamber filter in one legislature or one session, counted from the index alone (K-440,
-- decision 0498).
create index bills_chamber_session on core.bills (origin_chamber_id, session_id, jurisdiction_id)
  where removed_at is null;
-- Changed all day: vacuum often enough that index-only counts skip the table (K-440).
alter table core.bills set (autovacuum_vacuum_insert_scale_factor = 0.02, autovacuum_vacuum_scale_factor = 0.05,
                            autovacuum_analyze_scale_factor = 0.02);
-- A legislature's bills by change time: a panel's feed moves to its newest check only while no
-- bill changed since the count (decision 0483).
create index bills_jur_changed on core.bills (jurisdiction_id, changed_at);
-- K-976: the few bills a legislature took back, so an organization's exact count of bills leaves
-- them out without looking up every bill it named.
create index bills_removed on core.bills (id) where removed_at is not null;
-- K-734: a source bill-type filter in latest-action order. Introduced dates read the existing
-- bills_list_introduced expression, and stages the latest-action order (decision 0710).
create index bills_type_latest on core.bills
  (bill_type, coalesce(last_action_on, '-infinity'::date) desc, identifier, id)
  where removed_at is null;
-- The total of a list chosen by dates, from the index alone (K-1011, decision 0888).
create index bills_count_by_date on core.bills (last_action_on, jurisdiction_id)
  where removed_at is null and not coalesce(classification && array['appointment'], false);

-- Every source key that maps to a bill. Two sources for one state meet here (section 5).
create table core.bill_source_ids (
  source text not null,                          -- 'wa-wslws', 'openstates', 'govinfo'
  source_key text not null,                      -- 'ocd-bill/...', '2025-26/HB 1234', 'us-119-hr-3427'
  bill_id uuid not null references core.bills on delete cascade,
  content_hash bytea,                            -- this source's last snapshot hash (K-06, decision 0014)
  primary key (source, source_key)
);
create index bill_source_ids_bill on core.bill_source_ids (bill_id);

create table core.bill_relations (
  id uuid primary key default uuid_v7(),
  bill_id uuid not null references core.bills on delete cascade,
  related_bill_id uuid references core.bills,    -- null when the related bill is not stored yet
  related_identifier text,                       -- as the source wrote it
  kind text not null check (kind in ('companion', 'replaces', 'replaced_by', 'prior_session', 'similar', 'other')),
  source text not null,                          -- 'source' or the ML model name for 'similar'
  unique (bill_id, related_bill_id, kind)
);
-- The other direction of a relation, for the bill connections graph (K-575, K-576).
create index bill_relations_related on core.bill_relations (related_bill_id);

create table core.bill_sponsors (
  id uuid primary key default uuid_v7(),
  bill_id uuid not null references core.bills on delete cascade,
  person_id uuid references core.people,         -- null when the name did not match a person
  committee_id uuid references core.committees,  -- some bills are sponsored by a committee
  name_raw text not null,
  kind text not null check (kind in ('primary', 'cosponsor', 'requester', 'floor')),  -- 'floor': carries the bill in one chamber (0434)
  ordinal smallint not null,
  added_on date,
  removed_on date,
  -- A committee (linked through committee_id when one matched) or an office ('GOVERNOR') is not
  -- a missing person (K-225, decision 0306).
  entity text not null default 'person' check (entity in ('person', 'committee', 'office'))
);
-- Changed often: clear old rows early, so an index read visits few (K-991, decision 0880).
alter table core.bill_sponsors set (autovacuum_vacuum_scale_factor = 0.05, autovacuum_vacuum_insert_scale_factor = 0.05);
create unique index bill_sponsors_person on core.bill_sponsors (bill_id, person_id, kind) where person_id is not null;
-- Sponsors with no person and no committee yet: what the legislator matcher still reads (K-225).
create index bill_sponsors_unlinked on core.bill_sponsors (bill_id)
  where person_id is null and committee_id is null and entity = 'person';
-- A person's sponsored bills, and the bill list's sponsor filter (K-31).
create index bill_sponsors_person_bills on core.bill_sponsors (person_id, kind) where removed_on is null and person_id is not null;
-- The bill ids of a person's live sponsorships, read from the index alone: the dot beside Followed
-- legislators needs them on every workspace page (K-1237, decision 1004).
create index bill_sponsors_person_bill_ids on core.bill_sponsors (person_id, bill_id)
  where removed_on is null and person_id is not null;
-- A person's withdrawn sponsorships: the followed legislators' feed and count show them too (K-1063).
create index bill_sponsors_person_removed on core.bill_sponsors (person_id)
  where removed_on is not null and person_id is not null;
-- Every sponsor of one bill, linked to a person or not: the bill page's sponsor list (0008).
create index bill_sponsors_bill on core.bill_sponsors (bill_id);
-- Standing sponsorships linked to a person, by bill: sponsorsNotLoaded stops at the first (K-192).
create index bill_sponsors_linked on core.bill_sponsors (bill_id) where person_id is not null and removed_on is null;
-- K-734: a committee's sponsored bills, for the lookup tools' committee filter.
create index bill_sponsors_committee on core.bill_sponsors (committee_id, bill_id)
  where committee_id is not null and removed_on is null;

create table core.bill_actions (
  id uuid primary key default uuid_v7(),
  bill_id uuid not null references core.bills on delete cascade,
  ordinal integer not null,                      -- display order; not part of identity
  acted_on date not null,
  chamber_id text references core.chambers,      -- null for executive or other actors
  actor text not null default 'chamber' check (actor in ('chamber', 'committee', 'executive', 'other')),
  committee_id uuid references core.committees,
  description text not null,
  classification text[] not null default '{}',
  action_hash bytea not null,                    -- SHA-256(acted_on, chamber, normalized description)
  occurrence smallint not null default 1,        -- 2 for the second identical action on that day
  removed_at timestamptz,
  raw_object_id bigint references ingest.raw_objects,
  last_run_id bigint references ingest.runs,
  unique (bill_id, action_hash, occurrence)
);
-- Changed often: clear old rows early, so an index read visits few (K-991, decision 0880).
alter table core.bill_actions set (autovacuum_vacuum_scale_factor = 0.05, autovacuum_vacuum_insert_scale_factor = 0.05);
create index bill_actions_bill_date on core.bill_actions (bill_id, acted_on, ordinal);
-- Live actions that may say the bill died: the restage walks only those bills (K-185, 0273).
create index bill_actions_died on core.bill_actions (bill_id)
  where removed_at is null and (description ilike '%died%' or 'failure' = any (classification));
-- The last week's actions, of one legislature or all (K-430, decision 0500).
create index bill_actions_acted_on on core.bill_actions (acted_on) where removed_at is null;
-- K-734: a committee's bills, for the lookup tools' committee filter and grouping.
create index bill_actions_committee on core.bill_actions (committee_id, bill_id)
  where committee_id is not null and removed_at is null;

-- One floor result read from a source faster than BILLSTATUS (K-151, decision 0152): the Senate
-- Periodical Press Gallery floor log, the House Clerk floor summary (K-106, decision 0153), and
-- the Senate LIS floor activity file (K-151, decision 0244).
-- Its alert names the source. When the official action arrives it confirms the row (no second alert) or
-- corrects it (one correction alert). One row per bill, source, chamber, day, and kind of vote;
-- an edited post updates its row.
create table core.early_actions (
  id uuid primary key default uuid_v7(),
  bill_id uuid not null references core.bills on delete cascade,
  source text not null,                          -- 'us-senate-press', 'us-house-floor', 'pa-house-session', 'us-senate-floor', 'vt-legislature-milestones'
  chamber_id text not null references core.chambers,
  acted_on date not null,                        -- in the chamber's own time zone (rule 7)
  family text not null check (family in ('final', 'cloture', 'cloture_proceed', 'proceed', 'concur', 'recommit')),
  prevailed boolean not null,                    -- passed, adopted, agreed to, or invoked
  yeas integer,                                  -- null for a voice vote or unanimous consent
  nays integer,
  description text not null,                     -- the source's own line
  source_ref text not null,                      -- the source's id: a post id, the Clerk's unique-id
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

create table core.bill_versions (
  id uuid primary key default uuid_v7(),
  bill_id uuid not null references core.bills on delete cascade,
  source_version_key text not null,              -- stable id from the source; never the URL alone
  version_label text not null,                   -- 'Original', 'SHB', 'E2SSB', 'Enrolled'
  note text,
  version_date date,
  ordinal smallint not null,
  url text not null,
  media_type text,
  text_sha256 bytea,                             -- null until the text is fetched
  text_object_key text,                          -- extracted plain text in R2
  html_object_key text,
  pdf_object_key text,
  page_count smallint,
  removed_at timestamptz,
  raw_object_id bigint references ingest.raw_objects,
  last_run_id bigint references ingest.runs,
  text_from_ocr boolean not null default false,  -- text read by OCR from a scan (decision 0103)
  -- Moved by the bill_version_sections_rev triggers whenever the version's sections are written,
  -- so the statute links pass reads only changed versions (K-1050, decision 0917).
  sections_rev integer not null default 0,
  unique (bill_id, source_version_key)
);
-- Changed often: clear old rows early, so an index read visits few (K-991, decision 0880).
alter table core.bill_versions set (autovacuum_vacuum_scale_factor = 0.05, autovacuum_vacuum_insert_scale_factor = 0.05);
-- A text fetch reuses another version's text from the same URL (decision 0367).
create index bill_versions_url on core.bill_versions using hash (url);
-- The live versions with no text, which the bulk text jobs and the text backlog read (K-312).
create index bill_versions_no_text on core.bill_versions (bill_id)
  where text_sha256 is null and removed_at is null;

-- Sections of a version, the base text for amendment drafts (section 16).
create table core.bill_version_sections (
  id uuid primary key default uuid_v7(),
  version_id uuid not null references core.bill_versions on delete cascade,
  ordinal smallint not null,
  heading text not null,                         -- 'Sec. 1.', 'NEW SECTION. Sec. 4.'
  amends_cite text,                              -- 'RCW 49.46.020' when the section amends a statute
  change_kind text check (change_kind in ('amend', 'new', 'repeal', 'recodify', 'none')),
  body text compression lz4 not null,
  char_start integer not null,
  char_end integer not null,
  unique (version_id, ordinal)
);

-- Any statement that writes a version's sections moves its sections_rev once (K-1050, decision
-- 0917): the statute links pass compares it with the revision it last read.
create function core.bump_sections_rev() returns trigger
language plpgsql as $$
begin
  update core.bill_versions v set sections_rev = v.sections_rev + 1
   where v.id in (select distinct c.version_id from changed c);
  return null;
end $$;
create trigger bill_version_sections_rev_insert after insert on core.bill_version_sections
  referencing new table as changed
  for each statement execute function core.bump_sections_rev();
create trigger bill_version_sections_rev_update after update on core.bill_version_sections
  referencing new table as changed
  for each statement execute function core.bump_sections_rev();
create trigger bill_version_sections_rev_delete after delete on core.bill_version_sections
  referencing old table as changed
  for each statement execute function core.bump_sections_rev();

-- One printed-line map per version (decision 0050). Element i of each array is one printed line:
-- its page, its line number, and its character range in the clean text, in text order. One row
-- per version with compressed arrays is about 30 times smaller than one row per line.
create table core.bill_version_line_maps (
  version_id uuid primary key references core.bill_versions on delete cascade,
  pages smallint[] compression lz4 not null,
  lines smallint[] compression lz4 not null,
  char_starts integer[] compression lz4 not null,
  char_ends integer[] compression lz4 not null,
  check (cardinality(pages) = cardinality(lines)
     and cardinality(lines) = cardinality(char_starts)
     and cardinality(char_starts) = cardinality(char_ends))
);

-- The map as one row per printed line, for readers and amendment drafts.
create view core.bill_version_lines as
select m.version_id, u.page, u.line, u.char_start, u.char_end
  from core.bill_version_line_maps m
 cross join lateral unnest(m.pages, m.lines, m.char_starts, m.char_ends)
       as u(page, line, char_start, char_end);

-- Word diffs between two versions, computed by the worker, so the bill page never computes one
-- (K-12; AGENTS.md rules 24 and 25). The worker stores each version against its neighbours when
-- its text arrives; any other pair is computed when a reader asks for it, then kept (decision 0050).
create table core.bill_version_diffs (
  from_version_id uuid not null references core.bill_versions on delete cascade,
  to_version_id uuid not null references core.bill_versions on delete cascade,
  diff_version text not null,                    -- kestrel_ingest.text.diff.DIFF_VERSION
  words_added integer not null,
  words_removed integer not null,
  hunks jsonb compression lz4 not null,          -- changes with context, and page and line in each version
  created_at timestamptz not null default now(),
  primary key (from_version_id, to_version_id),
  check (from_version_id <> to_version_id)
);
create index bill_version_diffs_to on core.bill_version_diffs (to_version_id);

create table core.bill_documents (
  id uuid primary key default uuid_v7(),
  bill_id uuid not null references core.bills on delete cascade,
  version_id uuid references core.bill_versions,
  kind text not null check (kind in ('bill_report', 'committee_report', 'digest', 'veto_message', 'session_law', 'other')),
  title text not null,
  published_on date,
  url text not null,
  object_key text,
  sha256 bytea,
  unique (bill_id, url)
);

create table core.amendments (
  id uuid primary key default uuid_v7(),
  bill_id uuid not null references core.bills on delete cascade,
  version_id uuid references core.bill_versions, -- the text it amends
  identifier text not null,                      -- '1427-S AMH ORTI 123'
  sponsor_person_id uuid references core.people,
  sponsor_name_raw text,
  chamber_id text references core.chambers,
  committee_id uuid references core.committees,  -- null for a floor amendment
  status text not null check (status in ('drafted', 'offered', 'adopted', 'failed', 'withdrawn', 'ruled_out', 'not_considered')),
  offered_on date,
  resolved_on date,
  description text,
  url text,
  object_key text,
  source_key text not null unique,
  removed_at timestamptz,
  raw_object_id bigint references ingest.raw_objects,
  last_run_id bigint references ingest.runs
);
create index amendments_bill on core.amendments (bill_id);

create table core.summaries (
  id uuid primary key default uuid_v7(),
  version_id uuid not null references core.bill_versions on delete cascade,
  compare_to_version_id uuid references core.bill_versions, -- set for "what changed" notes
  style text not null check (style in ('plain', 'professional', 'what_changed')),
  prompt_version text not null,
  model text not null,
  body text not null,
  created_at timestamptz not null default now(),
  -- K-72 (decision 0251): the summary's language joins the cache key, and a cited summary keeps
  -- only the sentences the checker tied to the text, in core.summary_sentences. A Spanish
  -- summary is always cited, with its English sentences' citations.
  language text not null default 'en' check (language in ('en', 'es')),
  cited boolean not null default false,
  constraint summaries_spanish_cited check (language = 'en' or cited),
  constraint summaries_cache_key
    unique nulls not distinct (version_id, compare_to_version_id, style, language, prompt_version)
);
create index summaries_compare_to on core.summaries (compare_to_version_id)
  where compare_to_version_id is not null;

-- One row per kept sentence of a cited summary (K-72, spec section 18 B11, decision 0251), in
-- order. first_line and last_line count from 1 in the lines the model saw: the printed line map
-- when the version has one (page and line set), else the clean text's own lines (page and line
-- null). char_start and char_end are those lines' range in the clean text, end exclusive.
create table core.summary_sentences (
  summary_id uuid not null references core.summaries on delete cascade,
  ordinal smallint not null check (ordinal >= 1),
  body text not null check (char_length(body) between 1 and 600),
  first_line integer not null check (first_line >= 1),
  last_line integer not null,
  page_start smallint,
  line_start smallint,
  page_end smallint,
  line_end smallint,
  char_start integer not null check (char_start >= 0),
  char_end integer not null,
  primary key (summary_id, ordinal),
  check (last_line >= first_line and char_end > char_start),
  check ((page_start is null) = (line_start is null)
     and (line_start is null) = (page_end is null)
     and (page_end is null) = (line_end is null))
);

-- Detailed summaries (K-54, decision 0065): one structured machine summary per version and prompt
-- version, written by the summarize_detail job. body holds overview, changes, affected, money,
-- dates, and sections. input_chars is how much of the text the model read; text_chars the whole.
create table core.detailed_summaries (
  version_id uuid not null references core.bill_versions on delete cascade,
  prompt_version text not null,
  model text not null,
  body jsonb not null check (jsonb_typeof(body) = 'object'),
  input_chars integer not null check (input_chars >= 0),
  text_chars integer not null check (text_chars >= input_chars),
  created_at timestamptz not null default now(),
  primary key (version_id, prompt_version)
);
create index detailed_summaries_created on core.detailed_summaries (created_at); -- the daily budget

-- One policy direction per bill and prompt, tied to its source summary (K-856, decision 0764).
create table core.policy_directions (
  bill_id uuid not null references core.bills on delete cascade,
  prompt_version text not null,
  version_id uuid not null,
  summary_prompt_version text not null,
  model text not null,
  topic text not null check (length(topic) between 1 and 80),
  object text not null check (length(object) between 1 and 120),
  direction text not null check (direction in ('expands', 'restricts', 'mixed', 'neutral')),
  confidence text not null check (confidence in ('high', 'medium', 'low')),
  basis text not null check (length(basis) between 1 and 400),
  created_at timestamptz not null default now(),
  primary key (bill_id, prompt_version),
  foreign key (version_id, summary_prompt_version)
    references core.detailed_summaries (version_id, prompt_version) on delete cascade
);
create index policy_directions_summary on core.policy_directions (version_id, summary_prompt_version);

-- Summary lengths (K-61, decision 0072): a one-sentence summary (for sharing), a 100-word summary
-- (for client reports and emails), and a legal detail (sections, statutes, definitions, effective
-- dates, penalties) of one version, from one model call, written by the summarize_detail job.
-- A length the model did not give is null; a row has at least one.
create table core.summary_lengths (
  version_id uuid not null references core.bill_versions on delete cascade,
  prompt_version text not null,
  model text not null,
  one_sentence text check (char_length(one_sentence) between 1 and 280),
  hundred_words text check (char_length(hundred_words) > 0),
  legal jsonb check (jsonb_typeof(legal) = 'object'),
  input_chars integer not null check (input_chars >= 0),
  text_chars integer not null check (text_chars >= input_chars),
  created_at timestamptz not null default now(),
  primary key (version_id, prompt_version),
  check (one_sentence is not null or hundred_words is not null or legal is not null)
);
create index summary_lengths_created on core.summary_lengths (created_at); -- the daily budget

-- One MinHash signature per bill, of its newest version with text (decision 0065). bands are the
-- LSH band keys; two bills that share one are compared.
create table core.bill_minhash (
  bill_id uuid primary key references core.bills on delete cascade,
  version_id uuid not null references core.bill_versions on delete cascade,
  minhash_version text not null,                 -- kestrel_ingest.text.related.MINHASH_VERSION
  shingles integer not null check (shingles > 0),
  signature integer[] not null,
  bands bigint[] not null,
  created_at timestamptz not null default now()
);
create index bill_minhash_bands on core.bill_minhash using gin (bands);

-- Related bills by text similarity (decision 0065): up to 10 in the bill's own jurisdiction and
-- 10 in others, ranked within each group. similarity estimates the Jaccard overlap of the two
-- texts' 5-word shingles.
create table core.related_bills (
  bill_id uuid not null references core.bills on delete cascade,
  related_bill_id uuid not null references core.bills on delete cascade,
  same_jurisdiction boolean not null,
  rank smallint not null check (rank between 1 and 10),
  similarity real not null check (similarity > 0 and similarity <= 1),
  version_id uuid not null references core.bill_versions on delete cascade,
  related_version_id uuid not null references core.bill_versions on delete cascade,
  method text not null,                          -- MINHASH_VERSION
  computed_at timestamptz not null default now(),
  primary key (bill_id, related_bill_id),
  check (bill_id <> related_bill_id)
);
-- Changed often: clear old rows early, so an index read visits few (K-991, decision 0880).
alter table core.related_bills set (autovacuum_vacuum_scale_factor = 0.05, autovacuum_vacuum_insert_scale_factor = 0.05);
create index related_bills_related on core.related_bills (related_bill_id);

-- The full-text index of every live bill version's text (decision 0448). No text is stored: each
-- row is one chunk of a version's text in R2 (core.bill_versions.text_object_key) as a tsvector,
-- with positions, so a quoted phrase matches. A chunk is at most 4,000 words, under Postgres's
-- position limit (16,383) and far under the 1 MB tsvector limit, and repeats the last 40 words
-- of the chunk before it, so a phrase across the cut still matches. kestrel_ingest.text.
-- search_index writes it (the normalizer, rule 2). The bill, its session and stage, the
-- version's date and ordinal, and whether it is the bill's newest version with text are copied
-- here, so a search filters and orders its candidates from this table alone. A tsvector stays in
-- the row until the row passes about 2 KB (toast_tuple_target only applies past that), so about a
-- fifth of the rows hold theirs inline (decision 0482); a search reads only the matches inside a
-- window of the newest chunks (bill_text_search_date), so the row's width does not grow its reads.
create table core.bill_text_search (
  version_id uuid not null references core.bill_versions on delete cascade,
  chunk smallint not null check (chunk >= 0),
  bill_id uuid not null references core.bills on delete cascade,
  session_id uuid not null,                      -- the bill's, copied (it names the legislature)
  stage text not null,                           -- the bill's, copied; the bills_text_search trigger keeps it
  version_date date,
  ordinal smallint not null,
  latest boolean not null,                       -- the bill's newest version with text (decision 0392 order)
  text_sha256 bytea not null,                    -- the indexed text's hash: the same text is not read again
  chunker smallint not null,                     -- kestrel_ingest.text.search_index.CHUNKER
  char_start integer not null,                   -- the chunk's range in the clean text
  char_end integer not null check (char_end > char_start),
  doc tsvector compression lz4 not null,         -- to_tsvector('english', the chunk)
  indexed_at timestamptz not null default now(),
  primary key (version_id, chunk)
) with (toast_tuple_target = 128);
create index bill_text_search_doc on core.bill_text_search using gin (doc);
create index bill_text_search_bill on core.bill_text_search (bill_id);
-- The first date of a window of the newest chunks, of all legislatures or of one, and the window's
-- rows for a BitmapAnd with the GIN index (decision 0482).
create index bill_text_search_date on core.bill_text_search (version_date);
create index bill_text_search_session_date on core.bill_text_search (session_id, version_date);

-- Keeps the text index from showing a version's old or removed text (decision 0448): a version
-- that is removed, loses its text, gets a new text or moves to another bill drops its rows at
-- once, and each change queues an index_text job for the bill, which indexes the new text and
-- moves the bill's "latest" flag. The job key names the version's state, so a change never
-- waits behind a job already running for an older state.
create function core.bill_text_search_follow() returns trigger
language plpgsql as $$
declare
  v core.bill_versions;
begin
  if tg_op = 'DELETE' then
    v := old;
  else
    v := new;
  end if;
  if tg_op = 'UPDATE' and (new.removed_at is not null or new.text_sha256 is null
      or new.text_sha256 is distinct from old.text_sha256 or new.bill_id <> old.bill_id) then
    delete from core.bill_text_search where version_id = new.id;
  end if;
  if tg_op = 'UPDATE' and new.bill_id <> old.bill_id then
    insert into ingest.jobs (kind, payload, dedupe_key, priority)
    values ('index_text', jsonb_build_object('bill_id', old.bill_id),
            'index_text:' || old.bill_id || ':' || old.id || ':moved', 7)
    on conflict do nothing;
  end if;
  insert into ingest.jobs (kind, payload, dedupe_key, priority)
  values ('index_text', jsonb_build_object('bill_id', v.bill_id),
          'index_text:' || v.bill_id || ':' || v.id || ':'
            || coalesce(encode(v.text_sha256, 'hex'), 'none') || ':'
            || case when tg_op = 'DELETE' then 'deleted'
                    when v.removed_at is null then 'live' else 'removed' end, 7)
  on conflict do nothing;
  return null;
end
$$;
create trigger bill_versions_text_search_insert after insert on core.bill_versions
  for each row when (new.text_sha256 is not null and new.removed_at is null)
  execute function core.bill_text_search_follow();
create trigger bill_versions_text_search_update
  after update of text_sha256, removed_at, bill_id, version_label, ordinal, version_date
  on core.bill_versions
  for each row when (
    old.text_sha256 is distinct from new.text_sha256
    or old.removed_at is distinct from new.removed_at
    or old.bill_id <> new.bill_id
    or (new.text_sha256 is not null and (old.version_label, old.ordinal, old.version_date)
        is distinct from (new.version_label, new.ordinal, new.version_date)))
  execute function core.bill_text_search_follow();
create trigger bill_versions_text_search_delete after delete on core.bill_versions
  for each row when (old.text_sha256 is not null)
  execute function core.bill_text_search_follow();

-- A bill's stage and session, copied into its text index rows, follow the bill; a removed bill
-- drops its rows, and a bill that comes back queues its index job (decision 0448).
create function core.bill_text_search_bill() returns trigger
language plpgsql as $$
begin
  if new.removed_at is not null then
    delete from core.bill_text_search where bill_id = new.id;
  elsif new.stage is distinct from old.stage or new.session_id is distinct from old.session_id then
    update core.bill_text_search set stage = new.stage, session_id = new.session_id
     where bill_id = new.id and (stage, session_id) is distinct from (new.stage, new.session_id);
  end if;
  if new.removed_at is distinct from old.removed_at then
    insert into ingest.jobs (kind, payload, dedupe_key, priority)
    values ('index_text', jsonb_build_object('bill_id', new.id),
            'index_text:' || new.id || ':bill:'
              || case when new.removed_at is null then 'live' else 'removed' end, 7)
    on conflict do nothing;
  end if;
  return null;
end
$$;
create trigger bills_text_search after update of stage, session_id, removed_at on core.bills
  for each row when (old.stage is distinct from new.stage or old.session_id is distinct from new.session_id
                     or old.removed_at is distinct from new.removed_at)
  execute function core.bill_text_search_bill();

-- Comparisons of bills across legislatures (K-58, decision 0069): one machine-written synthesis
-- of how 2 to 6 bills differ, per set of bills, prompt version, and inputs. set_key is the bill
-- ids in sorted order joined by commas; inputs lists, per bill, which stored summary the model
-- read; inputs_key is the SHA-256 of that list, so new summaries make a new row.
create table core.bill_comparisons (
  id uuid primary key default uuid_v7(),
  set_key text not null,
  bill_ids uuid[] not null check (cardinality(bill_ids) between 2 and 6),
  inputs jsonb not null check (jsonb_typeof(inputs) = 'array'),
  inputs_key text not null,
  prompt_version text not null,
  model text not null,
  body jsonb not null check (jsonb_typeof(body) = 'object'),
  created_at timestamptz not null default now(),
  unique (set_key, prompt_version, inputs_key)
);
create index bill_comparisons_created on core.bill_comparisons (created_at); -- the daily budget

-- Executive orders (K-60, decision 0071): one row per order, written by the normalizer from the
-- Federal Register (federal-register-eo), the Washington Governor's table (wa-governor-eo), four
-- governor lists added by K-169 (decision 0596), five more added by K-567 (decision 0605), and
-- four more added by K-571 (decision 0609).
-- order_type keeps a proclamation, memorandum, directive, or administrative order from being
-- shown as an executive order.
-- changed_at moves only when content_hash changes (AGENTS.md rule 4). The hash covers every
-- content column, including order_type and full_text; text_fetched_at, the raw object, and the
-- run do not.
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
  order_type text not null default 'executive_order'
    check (order_type in ('executive_order', 'proclamation', 'memorandum',
                          'executive_directive', 'administrative_order')),
  unique (jurisdiction_id, number)
);
create index executive_orders_signed on core.executive_orders (jurisdiction_id, signed_on desc, number);
create index executive_orders_recent on core.executive_orders (signed_on desc, number);

------------------------------------------------------------------------------
-- 5. core: topics
------------------------------------------------------------------------------

create table core.topics (
  id text primary key,                           -- 'labor', 'labor.minimum-wage'
  parent_id text references core.topics,
  name text not null
);

create table core.subject_topic_map (
  jurisdiction_id text not null references core.jurisdictions,
  source_subject text not null,
  topic_id text not null references core.topics,
  primary key (jurisdiction_id, source_subject, topic_id)
);

create table core.bill_topics (
  bill_id uuid not null references core.bills on delete cascade,
  topic_id text not null references core.topics,
  source text not null check (source in ('subject_map', 'model', 'manual')),
  primary key (bill_id, topic_id)
);
create index bill_topics_topic on core.bill_topics (topic_id, bill_id);

------------------------------------------------------------------------------
-- 6. core: votes (section 15)
------------------------------------------------------------------------------

create table core.votes (
  id uuid primary key default uuid_v7(),
  session_id uuid not null references core.sessions,
  chamber_id text not null references core.chambers,
  bill_id uuid references core.bills,            -- null for votes not on a bill (nominations, rules)
  amendment_id uuid references core.amendments,
  committee_id uuid references core.committees,  -- null = floor vote
  voted_on date not null,
  voted_at timestamptz,                          -- only when the source gives a time
  motion text not null,
  motion_kind text not null check (motion_kind in (
    'passage', 'amendment', 'committee', 'procedural', 'concurrence', 'override', 'cloture', 'reconsider', 'other')),
  direction smallint check (direction in (-1, 1)), -- +1 when an aye moves the bill forward
  threshold text not null check (threshold in (
    'majority_elected', 'majority_voting', 'majority_committee',
    'two_thirds_elected', 'two_thirds_present', 'three_fifths_elected', 'sixty_percent_voting', 'other')),
  record_kind text not null check (record_kind in ('roll_call', 'voice', 'committee_report', 'unrecorded')),
  result text check (result in ('pass', 'fail')),
  reported_counts jsonb not null default '{}',   -- counts as the source printed them
  counts_match boolean,                          -- false holds the vote's alerts until a person checks it
  checked_by text,
  checked_at timestamptz,
  source_key text not null unique,
  removed_at timestamptz,
  raw_object_id bigint references ingest.raw_objects,
  last_run_id bigint references ingest.runs,
  replaced_by uuid references core.votes on delete set null,  -- the live row that took over this retired copy
  day_seq integer                               -- source order within a chamber, later is higher
);
create index votes_bill on core.votes (bill_id, voted_on);
create index votes_chamber_date on core.votes (chamber_id, voted_on desc);
create index votes_replaced_by on core.votes (replaced_by) where replaced_by is not null;
-- K-180: adapters find their own votes by source_key prefix ('nj-njleg:222:%').
create index votes_source_key_prefix on core.votes (source_key text_pattern_ops);
-- K-192: a chamber's or a session's standing roll calls, newest first in the person page's order,
-- so one person's recent votes and voting record walk a few dozen roll calls (decision 0279).
create index votes_chamber_roll_calls on core.votes (chamber_id, voted_on desc, voted_at desc nulls last, day_seq desc nulls last, id desc)
  where removed_at is null and record_kind = 'roll_call';
create index votes_session_roll_calls on core.votes (session_id, voted_on desc, voted_at desc nulls last, day_seq desc nulls last, id desc)
  where removed_at is null and record_kind = 'roll_call';
-- K-753: the adapters that wrote a session's roll calls, from the index alone (decision 0720).
create index votes_session_kind_run on core.votes (session_id, record_kind) include (last_run_id);
-- K-326: the floor vote list's roll calls of one chamber, counted from the index alone and paged
-- in its order, with no committee roll call to read and drop (decision 0399).
create index votes_floor_roll_calls on core.votes (chamber_id, voted_on desc, voted_at desc nulls last, day_seq desc nulls last, id desc)
  where committee_id is null and record_kind = 'roll_call' and removed_at is null;
-- Every legislature's floor roll calls, newest first (K-1047, decision 0914).
create index votes_floor_newest on core.votes (voted_on desc, voted_at desc nulls last, day_seq desc nulls last, id desc)
  where committee_id is null and record_kind = 'roll_call' and removed_at is null;
-- Words in the motion on the list of every legislature's floor roll calls (K-1044, decision 0912).
create index votes_floor_motion_trgm on core.votes using gin (motion gin_trgm_ops)
  where committee_id is null and record_kind = 'roll_call' and removed_at is null;
-- K-440: a vote's session from the index alone, for the sessions of members' casts (decision 0498).
create index votes_session_of on core.votes (id) include (session_id);
-- K-734: a committee's roll calls, for the lookup tools' committee filter.
create index votes_committee on core.votes (committee_id, bill_id)
  where committee_id is not null and removed_at is null;

create table core.vote_casts (
  id uuid primary key default uuid_v7(),
  vote_id uuid not null references core.votes on delete cascade,
  person_id uuid references core.people,
  name_raw text not null,
  position text not null check (position in (
    'aye', 'nay', 'present', 'not_voting', 'excused', 'absent', 'paired_aye', 'paired_nay',
    'do_pass', 'do_not_pass', 'without_recommendation', 'refer')),  -- the last four are report signatures
  party_at_vote text,
  district_at_vote text,
  seat_label text,
  source_member_id text                           -- the source's member id, to link the cast to a person later
);
create unique index vote_casts_person on core.vote_casts (vote_id, person_id) where person_id is not null;
create index vote_casts_person_lookup on core.vote_casts (person_id, vote_id);
-- Every cast on a vote, linked to a person or not, for tallies (k32_vote_casts_vote).
create index vote_casts_vote on core.vote_casts (vote_id);
-- Each party's casts on one vote, for a cast's party majority in core.vote_cast_flags (0008).
create index vote_casts_party on core.vote_casts (vote_id, party_at_vote) include (position)
  where party_at_vote is not null;
-- Linked casts with no party yet, for the people import's cast fill (K-185, decision 0273).
create index vote_casts_no_party on core.vote_casts (person_id, vote_id)
  where person_id is not null and party_at_vote is null;
-- Casts with no person yet, by vote: a roster change relinks only these (K-225).
create index vote_casts_unlinked on core.vote_casts (vote_id) where person_id is null;
-- Linked casts with no party, by vote: the read fallback of core.vote_cast_flags reads these.
create index vote_casts_vote_no_party on core.vote_casts (vote_id)
  where person_id is not null and party_at_vote is null;
-- Bulk inserts, few updates: vacuum often enough that index-only scans skip the heap (K-192).
alter table core.vote_casts set (autovacuum_vacuum_insert_scale_factor = 0.02, autovacuum_vacuum_scale_factor = 0.05,
                                 autovacuum_analyze_scale_factor = 0.02);

-- K-225 (decision 0306): a cast that has a person takes party and district from the person's role when it is
-- written, whichever writer links it: the role covering the vote date, else the nearest one in
-- the chamber, as commit.fill_cast_roles picks it (decision 0053). A stored value stays.
create function core.cast_role_fill() returns trigger
  language plpgsql
  set search_path = pg_catalog
as $$
declare
  role_party text;
  role_code text;
begin
  select pr.party, d.code into role_party, role_code
    from core.votes v
    join core.person_roles pr on pr.person_id = new.person_id and pr.chamber_id = v.chamber_id
    left join core.districts d on d.id = pr.district_id
   where v.id = new.vote_id
   order by (v.voted_on >= pr.start_date and (pr.end_date is null or v.voted_on < pr.end_date)) desc,
            abs(v.voted_on - pr.start_date)
   limit 1;
  new.party_at_vote := coalesce(new.party_at_vote, role_party);
  new.district_at_vote := coalesce(new.district_at_vote, role_code);
  return new;
end
$$;
create trigger vote_casts_role before insert or update of person_id on core.vote_casts
  for each row when (new.person_id is not null and (new.party_at_vote is null or new.district_at_vote is null))
  execute function core.cast_role_fill();

-- Derived values (section 15). Plain views, so they are always current when casts change.

-- Every cast with the party and district it had: the stored copy, else the person's role in
-- the vote's chamber on the vote date. No page depends on a fill job having run. The role join
-- applies only to a linked cast missing a copy.
create view core.cast_roles as
select x.id as cast_id,
       x.vote_id,
       x.person_id,
       x.name_raw,
       x.position,
       coalesce(x.party_at_vote, r.party) as party,
       coalesce(x.district_at_vote, d.code) as district
  from core.vote_casts x
  join core.votes v on v.id = x.vote_id
  -- The exclusion constraint on person_roles allows one role per person, chamber, and date,
  -- so this join adds no rows.
  left join core.person_roles r on (x.party_at_vote is null or x.district_at_vote is null)
                               and r.person_id = x.person_id and r.chamber_id = v.chamber_id
                               and r.start_date <= v.voted_on
                               and (r.end_date is null or r.end_date > v.voted_on)
  left join core.districts d on d.id = r.district_id;

-- One row per vote: counts by position from the casts, the ayes needed, and whether the casts
-- add up to the counts the source reported.
create view core.vote_tallies as
select v.id as vote_id,
       v.bill_id,
       v.session_id,
       v.chamber_id,
       v.committee_id,
       v.record_kind,
       v.threshold,
       ch.seats,
       coalesce(c.aye, 0) as aye,
       coalesce(c.nay, 0) as nay,
       coalesce(c.other, 0) as not_voting,
       coalesce(c.signatures, 0) as signatures,
       coalesce(c.total, 0) as casts,
       cm.members as committee_members,
       case v.threshold
         when 'majority_elected' then ch.seats / 2 + 1
         when 'majority_voting' then (coalesce(c.aye, 0) + coalesce(c.nay, 0)) / 2 + 1
         when 'majority_committee' then coalesce(cm.members, c.total) / 2 + 1
         when 'two_thirds_elected' then ceil(2 * ch.seats / 3.0)::int
         when 'two_thirds_present' then ceil(2 * (coalesce(c.aye, 0) + coalesce(c.nay, 0)) / 3.0)::int
         when 'three_fifths_elected' then ceil(3 * ch.seats / 5.0)::int
         when 'sixty_percent_voting' then ceil(0.6 * (coalesce(c.aye, 0) + coalesce(c.nay, 0)))::int
       end as needed,
       case when v.reported_counts = '{}'::jsonb then null
            else not exists (
              select from jsonb_each_text(v.reported_counts) r
               where r.value::int <> (select count(*) from core.vote_casts x
                                       where x.vote_id = v.id and x.position = r.key))
       end as casts_match
  from core.votes v
  join core.chambers ch on ch.id = v.chamber_id
  left join lateral (
    select count(*) filter (where x.position = 'aye')::int as aye,
           count(*) filter (where x.position = 'nay')::int as nay,
           count(*) filter (where x.position in ('present', 'not_voting', 'excused', 'absent', 'paired_aye', 'paired_nay'))::int as other,
           count(*) filter (where x.position in ('do_pass', 'do_not_pass', 'without_recommendation', 'refer'))::int as signatures,
           count(*)::int as total
      from core.vote_casts x where x.vote_id = v.id) c on true
  left join lateral (
    select count(distinct m.person_id)::int as members
      from core.committee_members m
     where m.committee_id = v.committee_id and m.session_id = v.session_id
       and (m.start_date is null or m.start_date <= v.voted_on)
       and (m.end_date is null or m.end_date > v.voted_on)
    having count(*) > 0) cm on v.committee_id is not null;

-- One row per party per roll call: the position more of the party's members took. A tie has
-- none, and independents (and casts with no party) have none.
create view core.vote_party_majorities as
select x.vote_id,
       x.party,
       count(*) filter (where x.position = 'aye')::int as aye,
       count(*) filter (where x.position = 'nay')::int as nay,
       case when count(*) filter (where x.position = 'aye') > count(*) filter (where x.position = 'nay') then 'aye'
            when count(*) filter (where x.position = 'nay') > count(*) filter (where x.position = 'aye') then 'nay'
       end as majority
  from core.cast_roles x
  join core.votes v on v.id = x.vote_id
 where v.record_kind = 'roll_call'
   and x.party is not null
   and x.party !~* '^(independent|nonpartisan|no party)'
 group by x.vote_id, x.party;

-- One row per cast on a roll call: its lean, its party majority, and whether it broke with it.
-- Signatures on a committee report are not roll call casts and never appear here (rule 9).
create view core.vote_cast_flags as
select x.cast_id,
       x.vote_id,
       v.bill_id,
       v.session_id,
       v.chamber_id,
       v.voted_on,
       x.person_id,
       x.position,
       x.party as party_at_vote,
       x.district as district_at_vote,
       case when v.direction is null then null
            when x.position = 'aye' then v.direction::int
            when x.position = 'nay' then -v.direction::int
       end as lean,
       pm.majority as party_majority,
       (x.position in ('aye', 'nay') and pm.majority is not null and x.position <> pm.majority) as broke_with_party
  from core.cast_roles x
  join core.votes v on v.id = x.vote_id
  left join lateral (
    -- The vote_party_majorities rule, read for this cast's own vote and party only, so a filter
    -- on a person or a session never groups every roll call (decision 0062). Casts with a
    -- stored party come from vote_casts_party; the few without one take their role's party.
    -- It reads only the cast's vote and party, so the planner caches it per vote and party.
    select case when count(*) filter (where y.position = 'aye') > count(*) filter (where y.position = 'nay') then 'aye'
                when count(*) filter (where y.position = 'nay') > count(*) filter (where y.position = 'aye') then 'nay'
           end as majority
      from (select s.position from core.vote_casts s
             where s.vote_id = x.vote_id and s.party_at_vote = x.party
            union all
            select u.position from core.vote_casts u
              join core.votes w on w.id = u.vote_id
              join core.person_roles ur on ur.person_id = u.person_id and ur.chamber_id = w.chamber_id
                                       and ur.start_date <= w.voted_on
                                       and (ur.end_date is null or ur.end_date > w.voted_on)
             where u.vote_id = x.vote_id and u.person_id is not null and u.party_at_vote is null
               and ur.party = x.party) y
     where x.party !~* '^(independent|nonpartisan|no party)') pm on true
 where v.record_kind = 'roll_call' and v.removed_at is null;

-- Members whose lean was +1 on one of a bill's roll calls and -1 on another, in one chamber.
create view core.vote_changed_sides as
select f.bill_id, f.chamber_id, f.person_id,
       count(*)::int as roll_calls,
       count(*) filter (where f.lean = 1)::int as with_bill,
       count(*) filter (where f.lean = -1)::int as against_bill
  from core.vote_cast_flags f
 where f.bill_id is not null and f.person_id is not null and f.lean is not null
 group by f.bill_id, f.chamber_id, f.person_id
having min(f.lean) = -1 and max(f.lean) = 1;

-- Multi-member districts whose members voted differently (aye against nay) on one roll call.
create view core.vote_split_districts as
select x.vote_id, x.district,
       count(*)::int as members,
       count(*) filter (where x.position = 'aye')::int as aye,
       count(*) filter (where x.position = 'nay')::int as nay
  from core.cast_roles x
  join core.votes v on v.id = x.vote_id
 where v.record_kind = 'roll_call' and v.removed_at is null and x.district is not null
 group by x.vote_id, x.district
having count(*) > 1
   and count(*) filter (where x.position = 'aye') > 0
   and count(*) filter (where x.position = 'nay') > 0;

-- Party unity per member per session (section 15 formula), with the party-break count. It reads
-- every roll call of the session, so no page reads it on open: pages read ml.member_party_unity,
-- which kestrel_ml.members writes by the same rules (K-462, decision 0515).
create view core.party_unity as
select f.person_id, f.session_id, f.chamber_id,
       count(*) filter (where f.position = f.party_majority)::int as with_party,
       count(*)::int as eligible,
       count(*) filter (where f.broke_with_party)::int as broke_with_party,
       round(count(*) filter (where f.position = f.party_majority)::numeric / count(*), 4) as unity
  from core.vote_cast_flags f
 where f.person_id is not null and f.position in ('aye', 'nay') and f.party_majority is not null
 group by f.person_id, f.session_id, f.chamber_id;

------------------------------------------------------------------------------
-- 7. core: hearings and testimony (sections 7, 18)
------------------------------------------------------------------------------

create table core.hearings (
  id uuid primary key default uuid_v7(),
  jurisdiction_id text not null references core.jurisdictions,
  session_id uuid references core.sessions,
  chamber_id text references core.chambers,
  committee_id uuid references core.committees,
  kind text not null default 'committee' check (kind in ('committee', 'joint_committee', 'work_session', 'floor', 'other')),
  starts_at timestamptz not null,
  ends_at timestamptz,
  location text,
  status text not null default 'scheduled' check (status in ('scheduled', 'changed', 'cancelled', 'held')),
  agenda_url text,
  video_url text,
  source_key text not null unique,
  content_hash bytea not null,                   -- drives hearing.changed events
  removed_at timestamptz,
  raw_object_id bigint references ingest.raw_objects,
  last_run_id bigint references ingest.runs
);
create index hearings_upcoming on core.hearings (jurisdiction_id, starts_at);
-- Every legislature's hearings in a window (K-430, decision 0500).
create index hearings_starts_at on core.hearings (starts_at) where removed_at is null;
-- A committee's hearings, upcoming and past (K-450, decision 0506).
create index hearings_committee on core.hearings (committee_id, starts_at) where removed_at is null;
-- Whether a committee sat in a session, removed hearings included (K-791, decision 0743).
create index hearings_committee_session on core.hearings (committee_id, session_id);

-- Agenda items. Replaces the hearing_bills name used in earlier drafts.
create table core.hearing_items (
  id uuid primary key default uuid_v7(),
  hearing_id uuid not null references core.hearings on delete cascade,
  ordinal smallint not null,
  bill_id uuid references core.bills,
  item_kind text not null check (item_kind in ('public_hearing', 'executive_action', 'work_session', 'other')),
  description text,
  testimony_key text,                            -- CSI agenda item id, used by the testimony adapter
  unique (hearing_id, ordinal)
);
create index hearing_items_bill on core.hearing_items (bill_id);

create table core.orgs (
  id uuid primary key default uuid_v7(),
  name text not null,
  normalized_name text not null unique,
  website text,
  pdc_filer_id text unique,
  merged_into uuid references core.orgs,         -- set when a review merges this org into another
  created_at timestamptz not null default now()
);
create index orgs_name_trgm on core.orgs using gin (normalized_name gin_trgm_ops);
-- K-939: the organization page follows merges down to every org merged into it.
create index orgs_merged_into on core.orgs (merged_into) where merged_into is not null;

create table core.org_aliases (
  alias_normalized text primary key,
  org_id uuid not null references core.orgs,
  source text not null,
  created_by text not null,                      -- 'matcher' or the reviewer's name
  created_at timestamptz not null default now()
);

create table core.org_match_queue (
  id uuid primary key default uuid_v7(),
  raw_name text not null,
  normalized_name text not null,
  candidate_org_id uuid references core.orgs,
  score real,
  source text not null,
  status text not null default 'open' check (status in ('open', 'matched', 'new_org', 'ignored')),
  resolved_by text,
  resolved_at timestamptz,
  unique (normalized_name, source)
);

-- Organizations only. Individuals are counted in core.testimony_counts, never named (RCW 42.56.070).
create table core.testimony (
  id uuid primary key default uuid_v7(),
  hearing_item_id uuid not null references core.hearing_items on delete cascade,
  bill_id uuid references core.bills,
  org_id uuid not null references core.orgs,
  position text not null check (position in ('pro', 'con', 'other')),
  mode text not null check (mode in ('testify', 'position_only', 'written')),
  remote boolean,
  people_count smallint not null default 1,      -- people who signed in for the org
  source_key text not null unique,
  raw_object_id bigint references ingest.raw_objects,
  last_run_id bigint references ingest.runs
);
create index testimony_bill on core.testimony (bill_id, position);
create index testimony_org on core.testimony (org_id);
create index testimony_hearing_item on core.testimony (hearing_item_id);

create table core.testimony_counts (
  hearing_item_id uuid not null references core.hearing_items on delete cascade,
  position text not null check (position in ('pro', 'con', 'other')),
  mode text not null check (mode in ('testify', 'position_only', 'written')),
  individual_count integer not null,
  last_run_id bigint references ingest.runs,
  primary key (hearing_item_id, position, mode)
);

------------------------------------------------------------------------------
-- 8. core: current law, fiscal notes, lobbying, PAC money (section 18)
------------------------------------------------------------------------------

-- One row per statute section per as-of date (K-168, decision 0599): a section's history is its
-- rows, and a redline is a diff of two. sha256 covers title, body, history, and notes; a read
-- with the same hash writes nothing (rule 4). as_of is the day, in the jurisdiction's zone, the
-- text was first read in this form.
create table core.statutes (
  id uuid primary key default uuid_v7(),
  jurisdiction_id text not null references core.jurisdictions,
  cite text not null,                            -- 'RCW 49.46.020'
  title text,
  body text not null,
  as_of date not null,
  url text not null,                             -- the file Kestrel read
  sha256 bytea not null,
  history text,                                  -- the session laws: '2019 c 236 s 2; 2017 c 2 s 3'
  notes text,                                    -- the Code Reviser's notes under the section
  first_seen_at timestamptz not null default now(),
  raw_object_id bigint references ingest.raw_objects,
  last_run_id bigint references ingest.runs,
  unique (jurisdiction_id, cite, as_of)
);
-- The words of the text beside its state, for the law on a topic (K-1187, decisions 0963 and 0965).
-- left() keeps the tsvector under its 1 MB limit; a query must use the same expression.
create index statutes_state_words on core.statutes using gin (jurisdiction_id, to_tsvector('english', left(body, 200000)));
-- The few texts that index holds only in part, which a comparison reads through (K-1186, decision 0964).
create index statutes_long_bodies on core.statutes (jurisdiction_id, cite) where octet_length(body) > 90000;

-- The browse tree (K-168, K-561): one row per structural level the source lists, from a title
-- down to a section. A node the source stops listing keeps its row with removed_at set; its
-- statutes rows stay as history. source_stamp is the source's listing date and size (or, for
-- the U.S. Code, the title's release point), so a weekly read fetches only changed files.
create table core.statute_nodes (
  id uuid primary key default uuid_v7(),
  jurisdiction_id text not null references core.jurisdictions,
  cite text not null,                            -- 'RCW 49.46.020', '42 U.S.C. 1983'
  level text not null check (level in (
    'title', 'subtitle', 'division', 'part', 'subpart', 'chapter', 'subchapter',
    'article', 'subdivision', 'section')),
  parent_cite text,                              -- null for a title
  sort_key text not null,
  heading text,                                  -- 'LABOR REGULATIONS', 'Minimum hourly wage.'
  source_url text not null,
  official_url text not null,                    -- the official copy a reader opens
  source_stamp text,
  first_seen_at timestamptz not null default now(),
  changed_at timestamptz not null default now(),
  removed_at timestamptz,
  last_run_id bigint references ingest.runs,
  depth smallint not null default 0 check (depth >= 0), -- 0 = title (K-561)
  section_count integer not null default 0 check (section_count >= 0), -- sections beneath (K-561)
  -- Direct children not removed, set by the statute loader at each load's finish, so the law
  -- pages never count them on open (K-709, decision 0690). A code whose every count is 0 has not
  -- been filled yet, and the pages count live for it. No CHECK: adding one would scan the table.
  child_count integer not null default 0,
  constraint statute_nodes_section_count_non_section
    check (level <> 'section' or section_count = 0),
  unique (jurisdiction_id, cite)
);
-- Changed often: clear old rows early, so an index read visits few (K-991, decision 0880).
alter table core.statute_nodes set (autovacuum_vacuum_scale_factor = 0.05, autovacuum_vacuum_insert_scale_factor = 0.05);
-- Live titles for dashboard law counts (decision 0809).
create index statute_nodes_roots on core.statute_nodes (jurisdiction_id, changed_at desc)
  include (section_count, last_run_id) where depth = 0 and removed_at is null;
create index statute_nodes_children on core.statute_nodes (jurisdiction_id, parent_cite, sort_key);
-- A state's page slug names the cite's last word (citeTail); the page finds the node by it (K-713,
-- decision 0693).
create index statute_nodes_cite_tail
  on core.statute_nodes (jurisdiction_id, split_part(cite, ' ', -1))
  where removed_at is null;

create index statute_search_cite on core.statute_nodes (lower(cite) text_pattern_ops, jurisdiction_id)
  where removed_at is null;
create index statute_search_number on core.statute_nodes (lower(split_part(cite, ' ', -1)) text_pattern_ops, jurisdiction_id)
  where removed_at is null;
create index statute_search_heading on core.statute_nodes using gin (to_tsvector('simple', heading))
  where removed_at is null;

-- The bill sections that change a statute (K-168). The normalizer fills it from
-- core.bill_version_sections: amends_cite for amendatory sections, and the section's first line
-- for repeals, recodifications, and sections added to a chapter. cite is the statute's
-- ('RCW 49.46.020', or 'RCW 49.46' for a section added to a chapter); it may name a statute not
-- stored yet.
create table core.statute_bill_links (
  id uuid primary key default uuid_v7(),
  jurisdiction_id text not null references core.jurisdictions,
  cite text not null,
  kind text not null check (kind in ('amends', 'repeals', 'adds', 'recodifies')),
  bill_id uuid not null references core.bills on delete cascade,
  version_id uuid not null references core.bill_versions on delete cascade,
  section_id uuid not null references core.bill_version_sections on delete cascade,
  -- The cite of every live node above the link's cite, from its parent up to its root (K-756,
  -- decision 0720). A structural page reads the links under it by containment instead of walking
  -- its subtree. Written by the loader with the links; '{}' until the first rebuild after deploy.
  ancestors text[] not null default '{}',
  unique (section_id, cite, kind)
);
create index statute_bill_links_cite on core.statute_bill_links (jurisdiction_id, cite);
create index statute_bill_links_bill on core.statute_bill_links (bill_id);
-- The bills under a structural part: `ancestors @> array[<cite>]` (K-756, decision 0720).
create index statute_bill_links_ancestors on core.statute_bill_links using gin (ancestors);
-- A section page's links under its cite ("X." or "X " and more), read as a byte range in any
-- collation (K-713, decision 0693; K-180).
create index statute_bill_links_cite_prefix
  on core.statute_bill_links (jurisdiction_id, cite text_pattern_ops);

-- The cites one stored section names (K-561). A section's references are replaced when its text
-- is read; the target may name a statute not stored yet. to_jurisdiction_id is the code a cite
-- belongs to, which is this jurisdiction's for every reference Kestrel parses today.
create table core.statute_references (
  id uuid primary key default uuid_v7(),
  jurisdiction_id text not null references core.jurisdictions,
  from_cite text not null,
  to_cite text not null,
  to_jurisdiction_id text not null references core.jurisdictions,
  kind text not null check (kind in ('cites', 'see_also')),
  first_seen_at timestamptz not null default now(),
  unique (jurisdiction_id, from_cite, to_cite)
);
create index statute_references_to on core.statute_references (to_jurisdiction_id, to_cite);

-- The code list the web serves (K-652, decision 0662). One row per jurisdiction whose code
-- Kestrel stores, written by the normalizer when that jurisdiction's load finishes (rule 2; the
-- web role reads only). Adding a state writes this row, and /law and its pages appear with no web
-- change. section_count is the number of live section nodes; a code with zero is not on the hub.
create table core.statute_codes (
  abbr text primary key check (abbr = lower(abbr)), -- 'wa', 'us', 'wv'
  jurisdiction_id text not null,                 -- core.jurisdictions.id; no foreign key: a fresh
                                                 -- database seeds no jurisdictions, and the loader
                                                 -- writes codes only after its nodes exist
  name text not null,                            -- 'Revised Code of Washington'
  short text not null,                           -- 'RCW'
  prefix text not null,                          -- the cite prefix: 'RCW', 'U.S.C.', 'W. Va. Code'
  source text not null,                          -- the ingest adapter: 'wa-rcw'
  time_zone text not null,                       -- 'America/Los_Angeles'
  home_url text not null,                        -- the official site, for a code with no sections
  slug_prefix text not null,                     -- the page segment: 'RCW-49.46.020', 'WV-1-1-1'
  section_count integer not null default 0 check (section_count >= 0),
  loaded_at timestamptz not null default now()   -- when the loader last finished this code
);
create index statute_codes_jurisdiction on core.statute_codes (jurisdiction_id);

-- How many bills in a session change a node, for every section and every ancestor (K-561).
-- Rebuilt by the daily `statutes links` step after the links, in one transaction per
-- jurisdiction. A bill that changes two sections of one node counts once in bills.
create table core.statute_activity (
  jurisdiction_id text not null references core.jurisdictions,
  cite text not null,
  session_id uuid not null references core.sessions on delete cascade,
  bills integer not null check (bills >= 0),
  sections integer not null check (sections >= 0),
  last_action_on date,
  computed_at timestamptz not null default now(),
  primary key (jurisdiction_id, cite, session_id)
);
create index statute_activity_asof on core.statute_activity (jurisdiction_id, session_id, computed_at desc);

-- Every bill that changes a jurisdiction's code, one row per bill (K-694, rule 25). The code's
-- page lists and counts these bills; counting every link at request time passed the 2 s statement
-- timeout on the largest codes (Minnesota, 362,000 links). Rebuilt with core.statute_activity
-- after the links, by the statute loader and the daily `statutes links` step.
-- No foreign keys: the table is derived from the links and rebuilt with them, the page joins
-- core.bills, and a key here waits for a lock that hours-long load transactions hold (decision 0686).
create table core.statute_code_bills (
  jurisdiction_id text not null,
  bill_id uuid not null,
  session_id uuid not null,
  computed_at timestamptz not null default now(),
  primary key (jurisdiction_id, bill_id)
);
create index statute_code_bills_session on core.statute_code_bills (jurisdiction_id, session_id);

-- The bills under each large structural part, one row per part and bill (K-780, decision 0736,
-- rule 25). A part is stored when its links' ancestors name it at least 5,000 times; its page
-- counts and lists these rows instead of every link under it. Rebuilt with the link ancestors by
-- every links rebuild. A part with no rows reads its links live, so the page is right before the
-- first rebuild and for every small part. Removed bills stay in; the page joins core.bills.
-- No foreign keys: the table is derived from the links and rebuilt with them, and a key here
-- waits for a lock that hours-long load transactions hold (decision 0686).
create table core.statute_part_bills (
  jurisdiction_id text not null,
  cite text not null,
  bill_id uuid not null,
  primary key (jurisdiction_id, cite, bill_id)
);

-- One row per OFM fiscal note package (K-94, decision 0112): one PDF holding the notes of every
-- agency that answered, at one point in time (Partial, Final, or Revised). OFM numbers each
-- package, and a package never changes once listed. changed_at moves only when content_hash
-- changes (rule 4); the hash covers the listed fields, not the parse.
create table core.fiscal_note_packages (
  package_id integer primary key,                -- OFM's packageId
  bill_id uuid not null references core.bills on delete cascade,
  version_id uuid references core.bill_versions on delete set null, -- null: a proposed substitute, or no stored version
  version_key text not null,                     -- the version costed, in document-name form: '1878-S.E'
  proposed boolean not null,                     -- a note on a proposed substitute
  amendment text,                                -- 'AMH CS H2077.1' for a note on an amendment
  status text not null check (status in ('partial', 'final', 'revised', 'published')),
  title text not null,
  published_on date,                             -- in the jurisdiction's time zone (rule 7); null when the source prints no date
  source_url text not null,                      -- the package PDF on fnspublic.ofm.wa.gov
  content_hash bytea not null,
  first_seen_at timestamptz not null default now(),
  changed_at timestamptz not null,
  removed_at timestamptz,                        -- left the OFM list
  parse_status text not null default 'pending' check (parse_status in ('pending', 'parsed', 'needs_review', 'failed', 'link_only')),
  parsed_at timestamptz,
  pdf_raw_object_id bigint references ingest.raw_objects,
  raw_object_id bigint references ingest.raw_objects,
  last_run_id bigint references ingest.runs,
  -- K-224, decision 0301: the fiscal office the note comes from, and its own key for the note.
  -- K-464, decision 0517: link-only notes the Maryland and New Jersey bill adapters read.
  -- K-468, decision 0521: and ten more bill adapters (PA, IA, LA, NE, KY, KS, DE, ID, NM, MO).
  -- K-478, decision 0530: and the CT, IL, MI, and OH adapters.
  -- K-477, decision 0529: NC, SC, VA and WI.
  -- K-496, decision 0546: AZ (the Joint Legislative Budget Committee).
  source text not null default 'wa-ofm' check (source in ('wa-ofm', 'tx-lbb', 'ut-lfa', 'wy-lso', 'me-ofpr', 'us-cbo', 'md-dls', 'nj-ols',
    'pa-approp', 'ia-lsa', 'la-lfo', 'ne-lfo', 'ky-lrc', 'ks-dob', 'de-cg', 'id-sop', 'nm-lfc', 'mo-oversight',
    'ct-ofa', 'il-agency', 'mi-hfa', 'mi-sfa', 'oh-lsc',
    'nc-frd', 'sc-rfa', 'va-dpb', 'wi-lrb',
    'az-jlbc')),
  source_key text                                -- '89R/HB00002I'; null for OFM, keyed by package_id
);
create unique index fiscal_note_packages_source_key on core.fiscal_note_packages (source, source_key) where source_key is not null;
-- Ids for packages from sources other than OFM, far above OFM's own packageIds.
create sequence core.fiscal_note_package_ids as integer start with 1000000000;
create index fiscal_note_packages_bill on core.fiscal_note_packages (bill_id, published_on desc, package_id desc);
create index fiscal_note_packages_due on core.fiscal_note_packages (package_id desc) where parse_status = 'pending';

create table core.fiscal_notes (
  id uuid primary key default uuid_v7(),
  bill_id uuid not null references core.bills on delete cascade,
  version_id uuid references core.bill_versions,
  agency text not null,
  published_on date not null,
  amounts jsonb not null,                        -- {"2025-27": {"General Fund-State 001-1": 251141}, ...}, as printed
  fte numeric(8, 2),                             -- the first biennium's FTE staff years
  local_impact boolean,
  source_url text not null,
  object_key text,
  parse_status text not null default 'parsed' check (parse_status in ('parsed', 'needs_review', 'failed')),
  -- One agency note in an OFM package (K-94, decision 0112).
  package_id integer references core.fiscal_note_packages on delete cascade,
  page smallint,                                 -- the note's first page in the package PDF
  agency_code text,                              -- OFM's agency number: '103', 'SDF'
  form text check (form in ('state', 'judicial', 'revenue', 'local')),
  impact text check (impact in ('none', 'indeterminate', 'estimated')),
  unique (package_id, page)
);

-- A session's fiscal note cost by biennium, fund, and agency (K-66, decision 0248), precomputed by
-- kestrel_ingest.fiscal.rollup after each fiscal note read (rule 25). Notes that did not parse are
-- their own not_parsed line, never a zero. Each line lists the notes and bills behind it.
create table core.fiscal_rollups (
  session_id uuid not null references core.sessions on delete cascade,
  line text not null check (line in ('total', 'fund', 'agency', 'not_parsed', 'indeterminate', 'no_impact', 'no_note', 'outside')),
  biennium text not null default '',             -- '2025-27' on total, fund, and agency lines; '' on the counts
  label text not null default '',                -- the fund (account as printed) or the agency; '' otherwise
  amount bigint,                                 -- whole dollars; null on a line that only counts
  note_count integer not null,
  bill_count integer not null,
  notes text[] not null,                         -- '<packageId>:<page>', or '<packageId>' for a package with no notes
  bill_ids uuid[] not null,
  computed_at timestamptz not null,
  primary key (session_id, line, biennium, label)
);

-- After enactment (spec section 18, B7; K-68, decision 0256): what a Washington session law says
-- about its dates and vetoes, from text/after_enactment.py.
-- One row per parsed session law (spec section 18, B7). changed_at moves only when content_hash
-- changes (rule 4). first_parsed_at never moves: a date before it is history and never alerts
-- (rule 5).
create table core.enactments (
  version_id uuid primary key references core.bill_versions on delete cascade,
  bill_id uuid not null references core.bills on delete cascade,
  parser_version text not null,                  -- 'k68-v1'
  content_hash bytea not null,                   -- SHA-256 of the parsed result
  approved_on date,                              -- the governor's approval, in the state's time zone
  partial_veto boolean not null,
  veto_message text,                             -- the governor's explanation, as printed
  first_parsed_at timestamptz not null default now(),
  changed_at timestamptz not null default now()
);
create index enactments_bill on core.enactments (bill_id);

-- Each effective date, expiration, or contingency the session law states. on_date is null when
-- the words give no date that parses, and the page shows "Not available" (section 18, rules for
-- part B). Empty sections means the whole act, less except_sections.
create table core.enactment_dates (
  version_id uuid not null references core.enactments on delete cascade,
  ordinal smallint not null,
  bill_id uuid not null references core.bills on delete cascade,
  kind text not null check (kind in ('effective', 'expires', 'contingent')),
  on_date date,
  sections smallint[] not null default '{}',
  except_sections smallint[] not null default '{}',
  cite text not null,                            -- 'Certificate of enrollment', 'Sec. 7'
  quote text not null,                           -- the words the date comes from
  primary key (version_id, ordinal)
);
create index enactment_dates_due on core.enactment_dates (on_date)
  where kind in ('effective', 'expires') and on_date is not null;

-- The sections the governor vetoed. A vetoed section keeps its text in the session law, shown
-- struck through.
create table core.vetoed_sections (
  version_id uuid not null references core.enactments on delete cascade,
  section smallint not null,
  bill_id uuid not null references core.bills on delete cascade,
  partial boolean not null,                      -- an item veto inside the section
  heading text not null,                         -- 'NEW SECTION. Sec. 4.'
  excerpt text not null,                         -- the section's first 300 characters
  primary key (version_id, section)
);

create table core.lobby_reports (
  id uuid primary key default uuid_v7(),
  jurisdiction_id text not null references core.jurisdictions,
  org_id uuid references core.orgs,              -- the client (employer); null until matched
  client_name_raw text not null,
  lobbyist_name text not null,                   -- a registered lobbyist or firm, published by the PDC
  period_start date not null,
  period_end date not null,
  compensation numeric(14, 2),
  expenses numeric(14, 2),
  subjects text[] not null default '{}',
  source_key text not null unique,
  raw_object_id bigint references ingest.raw_objects,
  last_run_id bigint references ingest.runs,
  -- K-245, decision 0329: one row per PDC L-2 report period, lobbyist (firm), and funding
  -- source. An amended report replaces the values in place under the same source_key.
  -- changed_at moves only when content_hash changes (rule 4).
  filer_pdc_id text,                             -- the lobbyist or firm's PDC id
  registration_id bigint,                        -- the L-1 registration named; null for own funds
  employer_pdc_id text,                          -- that registration's employer, once loaded
  own_funds boolean not null default false,      -- the source is the lobbyist's own funds
  report_id bigint,                              -- the current PDC report number
  sub_lobbyist_payments numeric(14, 2),
  issues text[] not null default '{}',           -- the issues lobbied, as written
  bill_numbers integer[] not null default '{}',  -- base numbers named on the report
  bills_as_written text[] not null default '{}', -- 'SB5796', '5083, 1686', as written
  lobbied text[] not null default '{}',          -- who was lobbied, as written
  source_url text,                              -- the report page; every PDC row has one
  content_hash bytea,                            -- every PDC row sets it; LD-2 rows may not
  first_seen_at timestamptz not null default now(),
  changed_at timestamptz not null default now(),
  removed_at timestamptz,                        -- the report no longer names this source
  -- K-957, decision 0859: the filer's page key for a state other than Washington ('or-123');
  -- null means 'pdc-' || filer_pdc_id.
  filer_key text,
  -- K-959, decision 0861: the states other than Washington. A pay range is never an amount:
  -- compensation stays null and no figure is taken from inside the range (high null: 'or more').
  compensation_low numeric(14, 2),
  compensation_high numeric(14, 2),
  filer_state_id text,                           -- the state's own id of the lobbyist or firm
  client_state_id text,                          -- the state's own id of the client, when it has one
  positions jsonb not null default '[]',         -- [{session, type, number, position, as_written}]; the number as written is in bills_as_written
  passed_through boolean not null default false  -- pay from a lobbying firm: not spending again
);
create index lobby_reports_org on core.lobby_reports (org_id, period_start);
create index lobby_reports_filer_period on core.lobby_reports (filer_pdc_id, period_start);
create index lobby_reports_report on core.lobby_reports (report_id);
create index lobby_reports_registration on core.lobby_reports (registration_id)
  where registration_id is not null;
create index lobby_reports_state_period on core.lobby_reports (jurisdiction_id, period_start)
  where filer_key is not null;
-- K-734: newest filings first, and the client, filer, and issue filters of find_lobbying.
create index lobby_reports_period_id on core.lobby_reports
  (period_start desc, period_end desc, id) where removed_at is null;
create index lobby_reports_client_trgm on core.lobby_reports
  using gin (client_name_raw gin_trgm_ops) where removed_at is null;
create index lobby_reports_filer_trgm on core.lobby_reports
  using gin (lobbyist_name gin_trgm_ops) where removed_at is null;
create index lobby_reports_subjects on core.lobby_reports using gin (subjects)
  where removed_at is null;

create table core.lobby_bill_links (
  org_id uuid not null references core.orgs,
  bill_id uuid not null references core.bills on delete cascade,
  period_start date not null,
  -- 'registration' (K-1041, decision 0911): a federal registration that names the bill, never
  -- counted in the money totals, which read 'report' alone.
  via text not null check (via in ('testimony', 'report', 'registration')),
  evidence jsonb not null,                       -- testimony id, or report source_key and page
  primary key (org_id, bill_id, period_start, via)
);
create index lobby_bill_links_bill on core.lobby_bill_links (bill_id);
create index lobby_bill_links_registrations on core.lobby_bill_links (bill_id)
  where via = 'registration';

-- Federal Lobbying Disclosure Act filings from LDA.gov (K-246, decision 0324). Each LD-2 also
-- writes a core.lobby_reports row (jurisdiction 'us') and core.lobby_bill_links rows (via 'report').
create table core.lda_issue_codes (
  code text primary key,                         -- 'ENV', the LDA general issue area code
  label text not null                            -- 'Environment/Superfund'
);

create table core.lda_registrants (
  id bigint primary key,                         -- the LDA registrant id
  house_registrant_id integer,
  name text not null,
  org_id uuid references core.orgs,              -- matched by normalized name
  state text,
  country text,
  content_hash bytea not null,
  changed_at timestamptz not null default now(),
  last_run_id bigint references ingest.runs
);
create index lda_registrants_org on core.lda_registrants (org_id);

create table core.lda_clients (
  id bigint primary key,                         -- the LDA client id: one registrant's client
  registrant_id bigint not null references core.lda_registrants,
  name text not null,
  org_id uuid references core.orgs,              -- matched by normalized name
  description text,
  state text,
  country text,
  government_entity boolean,
  self_select boolean,                           -- the registrant lobbies for itself
  effective_on date,
  content_hash bytea not null,
  changed_at timestamptz not null default now(),
  last_run_id bigint references ingest.runs
);
create index lda_clients_org on core.lda_clients (org_id);
create index lda_clients_registrant on core.lda_clients (registrant_id);

-- Registered lobbyists are named on the public filing (2 U.S.C. 1603, 1604). Not testimony: rule
-- 11 does not apply.
create table core.lda_lobbyists (
  id bigint primary key,                         -- the LDA lobbyist id
  name text not null,                            -- 'Ryan Shay'
  first_name text,
  middle_name text,
  last_name text not null,
  suffix text,
  content_hash bytea not null,
  changed_at timestamptz not null default now(),
  last_run_id bigint references ingest.runs
);

create table core.lda_filings (
  filing_uuid uuid primary key,
  filing_type text not null,                     -- 'RR', 'Q1', '2A', '3T', 'Q4Y', ...
  kind text not null check (kind in ('registration', 'report', 'termination')),
  amendment boolean not null,
  no_activity boolean not null,
  filing_year smallint not null,
  filing_period text not null check (filing_period in (
    'first_quarter', 'second_quarter', 'third_quarter', 'fourth_quarter', 'mid_year', 'year_end')),
  period_start date not null,
  period_end date not null,
  registrant_id bigint not null references core.lda_registrants,
  client_id bigint not null references core.lda_clients,
  income numeric(14, 2),
  expenses numeric(14, 2),
  expenses_method text,
  posted_at timestamptz not null,                -- when LDA.gov posted the filing
  termination_on date,
  document_url text not null,
  report_id uuid references core.lobby_reports on delete set null,
  content_hash bytea not null,
  changed_at timestamptz not null default now(),
  raw_object_id bigint references ingest.raw_objects,
  last_run_id bigint references ingest.runs
);
create index lda_filings_report on core.lda_filings (registrant_id, client_id, filing_year, filing_period);
create index lda_filings_posted on core.lda_filings (posted_at);
create index lda_filings_client_period on core.lda_filings (client_id, period_start);
-- K-734: the LDA filing behind a linked lobby_reports row, for find_lobbying.
create index lda_filings_report_id on core.lda_filings (report_id) where report_id is not null;

create table core.lda_activities (
  filing_uuid uuid not null references core.lda_filings on delete cascade,
  ordinal smallint not null,                     -- the activity's place on the filing, from 1
  issue_code text not null,
  description text not null default '',
  foreign_entity_issues text,
  government_entities text[] not null default '{}',
  primary key (filing_uuid, ordinal)
);
create index lda_activities_issue on core.lda_activities (issue_code);

create table core.lda_activity_lobbyists (
  filing_uuid uuid not null,
  ordinal smallint not null,
  lobbyist_id bigint not null references core.lda_lobbyists,
  covered_position text,                         -- the past government job the filing discloses
  is_new boolean not null default false,
  primary key (filing_uuid, ordinal, lobbyist_id),
  foreign key (filing_uuid, ordinal) references core.lda_activities on delete cascade
);
create index lda_activity_lobbyists_lobbyist on core.lda_activity_lobbyists (lobbyist_id);

-- A bill an activity names ('H.R. 1234'), in the Congress of the filing year. bill_id is null
-- until the bill is stored; the job retries unlinked mentions each run.
create table core.lda_bill_mentions (
  filing_uuid uuid not null,
  ordinal smallint not null,
  congress smallint not null,
  bill_type text not null,                       -- 'HR', 'S', 'HRES', ... (congress/identity.py)
  base_number integer not null,
  mention text not null,                         -- as written: 'H.R.1234'
  bill_id uuid references core.bills on delete set null,
  primary key (filing_uuid, ordinal, congress, bill_type, base_number),
  foreign key (filing_uuid, ordinal) references core.lda_activities on delete cascade
);
create index lda_bill_mentions_bill on core.lda_bill_mentions (bill_id);
create index lda_bill_mentions_unlinked on core.lda_bill_mentions (congress, bill_type, base_number)
  where bill_id is null;

-- Lobbyist employment registrations (PDC L-1): which lobbyist or firm works for which employer
-- in a year. Firms and employers only; individual agents are not stored.
create table core.lobby_employments (
  source_key text primary key,                   -- the PDC row id: '1074361-2028'
  jurisdiction_id text not null references core.jurisdictions,
  registration_id bigint not null,               -- the L-1 report number, which L-2 reports name
  lobbyist_pdc_id text not null,
  lobbyist_name text not null,                   -- a registered lobbyist or firm, published by the PDC
  employer_pdc_id text not null,
  employer_name_raw text not null,
  org_id uuid references core.orgs,
  contractor_pdc_id text,                        -- the firm that subcontracted this lobbyist
  contractor_name text,
  year smallint not null,
  months smallint[] not null default '{}',       -- the months registered, less exempt months
  source_url text,
  content_hash bytea not null,
  first_seen_at timestamptz not null default now(),
  changed_at timestamptz not null,
  raw_object_id bigint references ingest.raw_objects,
  last_run_id bigint references ingest.runs
);
create index lobby_employments_org on core.lobby_employments (org_id, year);
create index lobby_employments_lobbyist on core.lobby_employments (lobbyist_pdc_id, year);
create index lobby_employments_registration on core.lobby_employments (registration_id);

-- An employer's annual L-3 report totals: compensation paid and the expense lines, by year.
create table core.lobby_employer_years (
  source_key text primary key,                   -- the PDC row id: '17051-2028'
  jurisdiction_id text not null references core.jurisdictions,
  employer_pdc_id text not null,
  employer_name_raw text not null,
  org_id uuid references core.orgs,
  year smallint not null,
  compensation numeric(14, 2),
  total_expenses numeric(14, 2),
  amounts jsonb not null,                        -- every L-3 money column, as published
  source_url text,
  content_hash bytea not null,
  first_seen_at timestamptz not null default now(),
  changed_at timestamptz not null,
  raw_object_id bigint references ingest.raw_objects,
  last_run_id bigint references ingest.runs
);
create index lobby_employer_years_org on core.lobby_employer_years (org_id, year);

-- K-939, decision 0840: lobbying rollups for the public lobbying pages. Only the normalizer writes them
-- (kestrel_ingest.lobbying.rollups, after each PDC and LDA load), so no page adds up
-- lobby_reports or lda_filings when a reader opens it (rule 25). Each run computes every row in
-- temp tables and writes only the rows that differ. Federal and Washington money are never added
-- together: each row belongs to one jurisdiction, and a period is a federal quarter or a
-- Washington calendar year.
--
-- No foreign keys (decision 0686): the tables are derived and rebuilt from their sources, a key's
-- check would hold key-share locks on core.orgs and core.bills rows until the rollup commits and
-- could block the loaders, and the pages join core.orgs and core.bills, so a row for a removed
-- org or bill shows nothing and leaves at the next run.

-- One organization's lobbying in one jurisdiction and period. An org merged into another
-- (core.orgs.merged_into) is counted under the org it was merged into.
create table core.lobby_org_periods (
  org_id uuid not null,
  jurisdiction_id text not null,
  period_start date not null,                    -- a federal quarter, or a Washington year
  period_end date not null,
  name text not null,
  spend numeric(14, 2),                          -- each dollar once (decision 0840); null when none was reported
  basis text not null check (basis in ('lda-expenses', 'lda-income', 'pdc-l2', 'state-reports')),
  income numeric(14, 2),                         -- federal: outside firms' income; Washington: lobbyists' compensation
  expenses numeric(14, 2),                       -- federal: its own LD-2 expenses; Washington: lobbyists' expenses
  employer_total numeric(14, 2),                 -- Washington: the employer's own L-3 total, shown beside, never added
  reports integer not null,
  filers integer not null,                       -- lobbyists or firms that reported for it
  bills integer not null,
  issues text[] not null default '{}',           -- LDA issue codes, or PDC subjects as written
  filer_list jsonb not null default '[]',        -- [{key, name, amount, sub, self}, and low, high when the amount is a range]
  -- K-959, decision 0861: a sum that includes a pay range is a range, and spend is then null.
  spend_low numeric(14, 2),                      -- null: no range in the sum
  spend_high numeric(14, 2),                     -- null beside a spend_low: 'or more'
  reports_no_amount integer,                     -- reports that gave no amount; null: not counted for this source
  primary key (org_id, jurisdiction_id, period_start),
  constraint lobby_org_periods_range check (
    (spend is null or spend_low is null) and (spend_high is null or spend_low is not null))
);
create index lobby_org_periods_rank on core.lobby_org_periods
  (jurisdiction_id, period_start, spend desc nulls last, org_id);
-- K-978, decision 0875: a page of a state that reports ranges, or only registrations, in its order.
create index lobby_org_periods_range_rank on core.lobby_org_periods
  (jurisdiction_id, period_start, coalesce(spend, spend_low) desc nulls last,
   coalesce(spend, spend_high) desc nulls first, name, org_id)
  where jurisdiction_id <> 'ocd-jurisdiction/country:us/government'
    and jurisdiction_id <> 'ocd-jurisdiction/country:us/state:wa/government';
create index lobby_org_periods_filers_rank on core.lobby_org_periods
  (jurisdiction_id, period_start, filers desc, name, org_id)
  where jurisdiction_id <> 'ocd-jurisdiction/country:us/government'
    and jurisdiction_id <> 'ocd-jurisdiction/country:us/state:wa/government';
create index lobby_org_periods_name on core.lobby_org_periods using gin (name gin_trgm_ops);
create index lobby_org_periods_issues on core.lobby_org_periods using gin (issues);

-- One row per organization with any lobbying report: what its page shows besides the periods.
create table core.lobby_org_summaries (
  org_id uuid primary key,
  name text not null,
  jurisdictions text[] not null,
  first_period date not null,
  last_period date not null,
  reports integer not null,
  bill_count integer not null,
  bill_counts jsonb not null default '{}',       -- bills per jurisdiction: {"us": 3, "wa": 25}
  issues jsonb not null default '[]',            -- [{j, code, label, reports}]
  agencies jsonb not null default '[]',          -- [{j, name, reports}]
  positions jsonb not null default '[]',         -- federal covered positions: [{key, name, position, last}]
  filings jsonb not null default '[]'            -- the newest filings: [{j, start, end, filer, key, amount, url, form, read}]
);
create index lobby_org_summaries_name on core.lobby_org_summaries using gin (name gin_trgm_ops);

-- K-943, decision 0844: an agency's map finds the organizations whose LDA reports name it.
-- One key for an agency name as LDA.gov writes it ("Environmental Protection Agency (EPA)") and
-- as the Federal Register loader stores it in core.agencies.normalized_name: lower case, a
-- trailing parenthetical dropped, punctuation read as a space, a leading "the" dropped, and runs
-- of space collapsed. Only an exact key links an organization to an agency.
create function core.agency_name_key(name text) returns text
  language sql immutable parallel safe strict
  return regexp_replace(
    btrim(regexp_replace(
      regexp_replace(lower(regexp_replace(name, '\s*\([^()]*\)\s*$', '')), '[^[:alnum:]_[:space:]]', ' ', 'g'),
      '\s+', ' ', 'g')),
    '^the ', '');

-- The federal agency keys in a lobby_org_summaries.agencies list ([{j, name, reports}]).
create function core.lobby_us_agency_keys(agencies jsonb) returns text[]
  language sql immutable parallel safe
  return array(
    select distinct core.agency_name_key(e->>'name')
      from jsonb_array_elements(case when jsonb_typeof(agencies) = 'array' then agencies else '[]'::jsonb end) e
     where e->>'j' = 'us' and e->>'name' is not null
     order by 1);

create index lobby_org_summaries_us_agencies on core.lobby_org_summaries
  using gin (core.lobby_us_agency_keys(agencies));

-- A bill an organization's reports name, with the filings that name it. Serves the bill page's
-- Lobbying section (by bill) and the organization page's bills (by org).
create table core.lobby_org_bills (
  org_id uuid not null,
  bill_id uuid not null,
  jurisdiction_id text not null,
  first_period date not null,
  last_period date not null,
  last_period_end date not null,
  periods integer not null,
  filing_count integer not null,
  filings jsonb not null default '[]',           -- every filing, newest first: [{start, end, filer, key, url}]
  -- K-978: what those filings state on the bill, newest first, where the state's reports state a
  -- position: [{position, words, last, reports}]
  positions jsonb not null default '[]',
  primary key (org_id, bill_id)
);
create index lobby_org_bills_bill on core.lobby_org_bills (bill_id, last_period desc, org_id);
create index lobby_org_bills_org on core.lobby_org_bills (org_id, last_period desc, bill_id);

-- K-976, decision 0873: one row per bill that lobbying reports name, which a bill's connections and
-- its Lobbying section read by key. The lists hold what the page shows, best first.
create table core.lobby_bill_summaries (
  bill_id uuid primary key,
  jurisdiction_id text not null,
  orgs integer not null,                         -- the bill's rows in lobby_org_bills
  firms integer not null,                        -- filer keys on those rows' filings
  lobbyists integer not null,                    -- federal individual lobbyists on activities that name it
  top_orgs jsonb not null default '[]',          -- by filings: [{orgId, name, filings, last, start, filer, url}, and positions]
  top_firms jsonb not null default '[]',         -- by reports: [{key, name, reports, start, url}]
  top_lobbyists jsonb not null default '[]'      -- the same, 'lda-lobbyist-<id>' keys
);

-- One lobbyist or firm in one period. filer_key is the page address (decision 0840):
-- 'pdc-<PDC filer id>', 'lda-registrant-<LDA registrant id>', 'lda-lobbyist-<LDA lobbyist id>'.
create table core.lobby_filer_periods (
  filer_key text not null,
  jurisdiction_id text not null,
  period_start date not null,
  period_end date not null,
  name text not null,
  clients integer not null,
  compensation numeric(14, 2),                   -- PDC compensation, or LDA income; null for an LDA lobbyist
  expenses numeric(14, 2),
  reports integer not null,
  bills integer not null,
  client_list jsonb not null default '[]',       -- [{orgId, name, amount, expenses, sub, own, via, viaKey}, and low, high]
  compensation_low numeric(14, 2),               -- K-959: as lobby_org_periods.spend_low, for the pay alone
  compensation_high numeric(14, 2),
  reports_no_amount integer,
  primary key (filer_key, period_start),
  constraint lobby_filer_periods_range check (
    (compensation is null or compensation_low is null)
    and (compensation_high is null or compensation_low is not null))
);
create index lobby_filer_periods_rank on core.lobby_filer_periods
  (jurisdiction_id, period_start, compensation desc nulls last, filer_key);
create index lobby_filer_periods_name on core.lobby_filer_periods using gin (name gin_trgm_ops);

create table core.lobby_filer_summaries (
  filer_key text primary key,
  jurisdiction_id text not null,
  name text not null,
  first_period date not null,
  last_period date not null,
  reports integer not null,
  bill_count integer not null,
  bills jsonb not null default '[]',             -- [{billId, last, reports}, and positions], newest first
  issues jsonb not null default '[]',            -- [{code, label, reports}]
  positions jsonb not null default '[]'          -- an LDA lobbyist's covered positions, as filed
);
create index lobby_filer_summaries_name on core.lobby_filer_summaries using gin (name gin_trgm_ops);

-- One jurisdiction's totals in one period, the issues lobbied most, and what changed.
create table core.lobby_jurisdiction_periods (
  jurisdiction_id text not null,
  period_start date not null,
  period_end date not null,
  spend numeric(16, 2),
  reports integer not null,
  orgs integer not null,
  filers integer not null,
  bills integer not null,
  issues jsonb not null default '[]',            -- the 15 most named: [{code, label, reports, orgs}]
  changes jsonb not null default '{}',           -- {basis, through, rows: [{orgId, name, now, before}]}
  spend_low numeric(16, 2),                      -- K-959: as in lobby_org_periods
  spend_high numeric(16, 2),
  reports_no_amount integer,
  primary key (jurisdiction_id, period_start),
  constraint lobby_jurisdiction_periods_range check (
    (spend is null or spend_low is null) and (spend_high is null or spend_low is not null))
);

-- Each source's newest finished run, written by every rollup call even when nothing else changed,
-- so the pages' as-of times never wait on a change to the reports. Whether a period is past its
-- filing deadline is worked out from its end date when a page reads it, never stored.
create table core.lobby_sources (
  jurisdiction_id text primary key,
  adapter text not null,                         -- 'us-lda', 'wa-pdc'
  read_at timestamptz
);

-- K-957, decision 0859: one digest per organization, filer and period of each place (K-959,
-- decision 0861), an order-free sum of hashes over every input row of that place that can change
-- the key's rollup rows. The rollup recomputes only the keys whose digest moved and writes a key's
-- digest in the same transaction as its rows.
create table core.lobby_rollup_digests (
  kind text not null constraint lobby_rollup_digests_kind_check
    check (kind in ('org', 'filer', 'period', 'bill')),
  key text not null,                             -- a core.orgs id, a filer_key, a period's first day, or a core.bills id
  digest bytea not null,
  jurisdiction_id text not null default '',      -- '': stored before K-959, for every place together
  primary key (jurisdiction_id, kind, key)
);

-- PAC money to legislators only. No individual donors are stored.
create table core.pacs (
  id uuid primary key default uuid_v7(),
  jurisdiction_id text not null references core.jurisdictions,
  name text not null,
  filer_id text not null,
  org_id uuid references core.orgs,
  unique (jurisdiction_id, filer_id)
);

create table core.pac_contributions (
  id uuid primary key default uuid_v7(),
  pac_id uuid not null references core.pacs,
  person_id uuid references core.people,
  recipient_name_raw text not null,
  amount numeric(12, 2) not null,
  contributed_on date not null,
  election_year smallint,
  source_key text not null unique,
  raw_object_id bigint references ingest.raw_objects
);
create index pac_contributions_person on core.pac_contributions (person_id, contributed_on);

create table core.civic_links (
  jurisdiction_id text not null references core.jurisdictions,
  kind text not null check (kind in ('comment_form', 'testimony_signup', 'election_office', 'voter_registration', 'ballot_lookup', 'other')),
  url_pattern text not null,                     -- may hold {bill}, {session}, {hearing}
  label text not null,
  checked_on date not null,
  primary key (jurisdiction_id, kind)
);

-- Agency rules (K-938, decision 0839): administrative codes, register filings, and rulemakings,
-- for every jurisdiction; Washington's WAC and State Register first. Apart from core.statute_*:
-- the statute load marks unseen nodes removed, and core.statute_codes holds one code per
-- jurisdiction. Contact people are never stored; a filing links to its source.
-- One row per administrative code Kestrel stores: the WAC now, the CFR and other states later.
-- No foreign key to core.jurisdictions, as in core.statute_codes: a fresh database seeds none.
create table core.rule_codes (
  code text primary key check (code = lower(code)),  -- 'wac', 'cfr'
  jurisdiction_id text not null,
  name text not null,                            -- 'Washington Administrative Code'
  short text not null,                           -- 'WAC'
  source text not null,                          -- the ingest adapter: 'wa-wac'
  time_zone text not null,                       -- 'America/Los_Angeles'
  home_url text not null,
  section_count integer not null default 0 check (section_count >= 0),
  loaded_at timestamptz not null default now()
);
create index rule_codes_jurisdiction on core.rule_codes (jurisdiction_id);

-- The browse tree, one row per title, chapter, and section, the same shape as core.statute_nodes.
-- A section the code repealed keeps its row with status 'repealed' and the source's disposition
-- words; a node the source stops listing gets removed_at.
create table core.rule_nodes (
  id uuid primary key default uuid_v7(),
  code text not null references core.rule_codes,
  cite text not null,                            -- 'WAC 16', 'WAC 16-104', 'WAC 16-104-150'
  level text not null check (level in ('title', 'chapter', 'section')),
  parent_cite text,
  sort_key text not null,
  heading text,
  status text not null default 'current' check (status in ('current', 'repealed')),
  disposition text,                              -- 'Repealed by WSR 87-16-075 (Order 1945), filed 8/4/87.'
  source_url text not null,
  official_url text not null,
  source_stamp text,                             -- the listing's date and size
  depth smallint not null default 0 check (depth >= 0),
  section_count integer not null default 0 check (section_count >= 0),
  child_count integer not null default 0 check (child_count >= 0),
  first_seen_at timestamptz not null default now(),
  changed_at timestamptz not null default now(),
  removed_at timestamptz,
  last_run_id bigint references ingest.runs,
  constraint rule_nodes_section_count_non_section check (level <> 'section' or section_count = 0),
  unique (code, cite)
);
create index rule_nodes_children on core.rule_nodes (code, parent_cite, sort_key);
create index rule_nodes_roots on core.rule_nodes (code, sort_key) where depth = 0 and removed_at is null;
create index rule_nodes_run on core.rule_nodes (last_run_id);
create index rule_nodes_cite on core.rule_nodes (lower(cite) text_pattern_ops) where removed_at is null;
create index rule_nodes_heading on core.rule_nodes using gin (to_tsvector('simple', coalesce(heading, '')))
  where removed_at is null;

-- One row per section per as-of date, like core.statutes. sha256 covers title, body, and
-- history; the same hash writes nothing (rule 4).
create table core.rule_texts (
  id uuid primary key default uuid_v7(),
  code text not null references core.rule_codes,
  cite text not null,
  title text,
  body text not null,
  history text,
  as_of date not null,                           -- in the code's zone (rule 7)
  url text not null,
  sha256 bytea not null,
  first_seen_at timestamptz not null default now(),
  raw_object_id bigint references ingest.raw_objects,
  last_run_id bigint references ingest.runs,
  unique (code, cite, as_of)
);
create index rule_texts_raw on core.rule_texts (raw_object_id);
create index rule_texts_run on core.rule_texts (last_run_id);
create index rule_texts_search on core.rule_texts using gin (to_tsvector('english', coalesce(title, '') || ' ' || body));

-- Rulemaking agencies, boards, and commissions. normalized_name is lower case with
-- punctuation and runs of spaces removed; "Health, Department of" and "DEPARTMENT OF HEALTH"
-- are kept apart only by the source's own order of words.
create table core.agencies (
  id uuid primary key default uuid_v7(),
  jurisdiction_id text not null references core.jurisdictions,
  name text not null,                            -- 'Agriculture, Department of'
  normalized_name text not null,
  parent_id uuid references core.agencies,       -- the agency a board files under
  code_titles text[] not null default '{}',      -- the WAC titles the source links to it: '{16}'
  source_url text,
  first_seen_at timestamptz not null default now(),
  changed_at timestamptz not null default now(),
  last_run_id bigint references ingest.runs,
  unique (jurisdiction_id, normalized_name)
);
create index agencies_parent on core.agencies (parent_id);
create index agencies_run on core.agencies (last_run_id);
create index agencies_titles on core.agencies using gin (code_titles);
-- K-943: agency names typed into the connections explorer's picker.
create index agencies_name_trgm on core.agencies using gin (name gin_trgm_ops);
create index agencies_name_prefix on core.agencies (lower(name) text_pattern_ops);

-- One rulemaking: the filings from a preproposal to a final rule, grouped by the earlier filing
-- each one cites. key is the earliest document number in the chain. stage is the newest
-- filing's; next_on is its next date (a hearing, the comment deadline, or the effective date).
create table core.rulemakings (
  id uuid primary key default uuid_v7(),
  jurisdiction_id text not null references core.jurisdictions,
  key text not null,                             -- '26-13-106'
  agency_id uuid references core.agencies,
  title text,
  stage text not null check (stage in (
    'preproposal', 'proposed', 'supplemental', 'expedited', 'emergency', 'final', 'withdrawn')),
  stage_on date,                                 -- the newest filing's filed date; null if none says
  next_kind text check (next_kind in ('hearing', 'comments_close', 'intended_adoption', 'effective', 'expires')),
  next_on date,
  first_filed_on date,
  filing_count integer not null default 1 check (filing_count >= 1),
  first_seen_at timestamptz not null default now(),
  changed_at timestamptz not null default now(),
  last_run_id bigint references ingest.runs,
  unique (jurisdiction_id, key),
  check ((next_kind is null) = (next_on is null))
);
create index rulemakings_recent on core.rulemakings (jurisdiction_id, stage_on desc, key);
create index rulemakings_agency on core.rulemakings (agency_id, stage_on desc);
create index rulemakings_next on core.rulemakings (next_on) where next_on is not null;
create index rulemakings_run on core.rulemakings (last_run_id);

-- One register filing. Contact names, phone numbers, and emails are not stored; source_url is
-- the filing itself.
create table core.rule_filings (
  id uuid primary key default uuid_v7(),
  jurisdiction_id text not null references core.jurisdictions,
  document_number text not null,                 -- '26-24-057'
  issue text,                                    -- '26-24'
  kind text not null check (kind in (
    'preproposal', 'proposed', 'supplemental', 'expedited', 'emergency', 'final', 'withdrawal',
    'notice', 'other')),
  source_kind text not null,                     -- the source's type: 'PROPOSED RULES', 'Rule'
  agency_id uuid references core.agencies,
  rulemaking_id uuid references core.rulemakings on delete set null,
  title text,
  summary text,
  filed_on date,                                 -- dates in the jurisdiction's zone (rule 7)
  published_on date,
  comments_close_on date,
  intended_adoption_on date,
  effective_on date,
  expires_on date,
  prior_numbers text[] not null default '{}',    -- the earlier filings it continues: '{26-13-106}'
  source_url text not null,
  source_stamp text,                             -- the listing's date and size
  source_key text not null unique,               -- 'wa-wsr:26-24-057'
  content_hash bytea not null,
  first_seen_at timestamptz not null default now(),
  changed_at timestamptz not null default now(),
  raw_object_id bigint references ingest.raw_objects,
  last_run_id bigint references ingest.runs,
  search tsvector generated always as (
    setweight(to_tsvector('english', document_number), 'A') ||
    setweight(to_tsvector('english', coalesce(title, '')), 'B') ||
    setweight(to_tsvector('english', coalesce(summary, '')), 'C')) stored,
  action text,                                   -- the source's action: 'Final rule; correction.'
  comment_url text,                              -- where readers comment (K-942)
  regulation_id_numbers text[] not null default '{}',  -- the Register's RINs (K-942)
  docket_ids text[] not null default '{}',       -- the Register's dockets (K-942)
  unique (jurisdiction_id, document_number)
);
create index rule_filings_published on core.rule_filings (jurisdiction_id, published_on desc, document_number);
create index rule_filings_filed on core.rule_filings (jurisdiction_id, filed_on desc, document_number);
create index rule_filings_filed_order on core.rule_filings (jurisdiction_id, filed_on desc nulls last, published_on desc nulls last, document_number desc);
create index rule_filings_open_comments on core.rule_filings (comments_close_on, jurisdiction_id)
  where comments_close_on is not null;
create index rule_filings_effective on core.rule_filings (effective_on, jurisdiction_id)
  where effective_on is not null and kind in ('final', 'emergency');
create index rule_filings_agency on core.rule_filings (agency_id, filed_on desc);
create index rule_filings_rulemaking on core.rule_filings (rulemaking_id, filed_on);
create index rule_filings_prior on core.rule_filings using gin (prior_numbers);
create index rule_filings_rins on core.rule_filings using gin (regulation_id_numbers);
create index rule_filings_dockets on core.rule_filings using gin (docket_ids);
create index rule_filings_raw on core.rule_filings (raw_object_id);
create index rule_filings_run on core.rule_filings (last_run_id);
create index rule_filings_search on core.rule_filings using gin (search);
create index rule_filings_title_trgm on core.rule_filings using gin (title gin_trgm_ops);

-- Every agency a filing names, in the source's order; agency_id above is its lead agency. A
-- joint rule has more than one (K-942).
create table core.rule_filing_agencies (
  id uuid primary key default uuid_v7(),
  filing_id uuid not null references core.rule_filings on delete cascade,
  agency_id uuid not null references core.agencies on delete cascade,
  ordinal smallint not null check (ordinal >= 1),
  unique (filing_id, agency_id),
  unique (filing_id, ordinal)
);
create index rule_filing_agencies_agency on core.rule_filing_agencies (agency_id);

-- The code sections a filing adds, amends, or repeals, from its rule text and its list of rules
-- affected; 'mentions' is a section a preproposal names as its subject. cite may name a chapter.
create table core.rule_filing_sections (
  id uuid primary key default uuid_v7(),
  filing_id uuid not null references core.rule_filings on delete cascade,
  code text not null references core.rule_codes,
  cite text not null,                            -- 'WAC 16-104-005', 'WAC 173-167'
  action text not null check (action in ('adds', 'amends', 'repeals', 'mentions')),
  caption text,
  unique (filing_id, code, cite, action)
);
create index rule_filing_sections_cite on core.rule_filing_sections (code, cite text_pattern_ops);

-- The register filings that add, amend, or repeal each part of a rule code, for every section and
-- every part above it (K-1233, decision 1001, rule 25). A filing that changes two sections of one
-- chapter counts once for the chapter; a filing that only mentions a section is not counted.
-- The row with an empty cite counts the whole code's filings, each once. Rebuilt by every rules run
-- after its filings and nodes. A part with no row has no such filing.
-- No foreign keys: the table is derived, and a key here waits for a lock that long loads hold
-- (decision 0686).
create table core.rule_activity (
  code text not null,
  cite text not null,
  filings integer not null check (filings > 0),
  last_filed_on date,
  computed_at timestamptz not null default now(),
  primary key (code, cite)
);

-- The statutes a filing names as its authority or as the law it implements. statute_node_id is
-- the stored statute node with that cite, when there is one at ingest.
create table core.rule_filing_statutes (
  id uuid primary key default uuid_v7(),
  filing_id uuid not null references core.rule_filings on delete cascade,
  jurisdiction_id text not null references core.jurisdictions,
  cite text not null,                            -- 'RCW 17.24.011', 'RCW 17.24'
  kind text not null check (kind in ('authority', 'implements')),
  statute_node_id uuid references core.statute_nodes on delete set null,
  unique (filing_id, cite, kind)
);
create index rule_filing_statutes_cite on core.rule_filing_statutes (jurisdiction_id, cite);
-- A law's rulemakings, and those of every law under it, as a byte range (K-991, decision 0880).
create index rule_filing_statutes_prefix
  on core.rule_filing_statutes (jurisdiction_id, cite text_pattern_ops);
create index rule_filing_statutes_node on core.rule_filing_statutes (statute_node_id);

-- The bills a filing names, linked only on a certain match: 'session_law' matched the session
-- law chapter to the bill's own session law or final action; 'number_and_session' matched the
-- bill number in the session the filing's own words give.
create table core.rule_filing_bills (
  id uuid primary key default uuid_v7(),
  filing_id uuid not null references core.rule_filings on delete cascade,
  bill_id uuid not null references core.bills on delete cascade,
  cited text not null,                           -- 'SHB 2088 (chapter 18, Laws of 2026)'
  how text not null check (how in ('session_law', 'number_and_session')),
  unique (filing_id, bill_id)
);
create index rule_filing_bills_bill on core.rule_filing_bills (bill_id);

-- A proposal's hearings: the date, the start time, the place, and a meeting link.
create table core.rule_hearings (
  id uuid primary key default uuid_v7(),
  filing_id uuid not null references core.rule_filings on delete cascade,
  ordinal smallint not null check (ordinal >= 1),
  held_on date not null,
  starts_at time,
  place text,
  link text,
  unique (filing_id, ordinal)
);
create index rule_hearings_held on core.rule_hearings (held_on);

-- The statutes one code section names: its statutory authority, or a cite in its text.
create table core.rule_statute_refs (
  id uuid primary key default uuid_v7(),
  code text not null references core.rule_codes,
  cite text not null,                            -- 'WAC 16-104-150'
  statute_jurisdiction_id text not null references core.jurisdictions,
  statute_cite text not null,                    -- 'RCW 69.25'
  kind text not null check (kind in ('authority', 'cites')),
  unique (code, cite, statute_cite, kind)
);
create index rule_statute_refs_statute on core.rule_statute_refs (statute_jurisdiction_id, statute_cite);
-- A law's rules, and those of every law under it, as a byte range (K-991, decision 0880).
create index rule_statute_refs_prefix
  on core.rule_statute_refs (statute_jurisdiction_id, statute_cite text_pattern_ops);

-- Rule events, written only by core.record_rule_event(), which skips a repeat of the same
-- (jurisdiction, type, subject, dedupe_key). Backfill runs write none (rule 5).
create table core.rule_events (
  id bigint generated always as identity primary key,
  jurisdiction_id text not null references core.jurisdictions,
  type text not null check (type in (
    'filing.published', 'filing.changed', 'hearing.scheduled',
    'section.added', 'section.changed', 'section.repealed')),
  subject text not null,                         -- '26-24-057', 'WAC 16-104-150'
  dedupe_key text not null,
  filing_id uuid references core.rule_filings on delete set null,
  rulemaking_id uuid references core.rulemakings on delete set null,
  occurred_on date,
  detected_at timestamptz not null default now(),
  payload jsonb not null,
  run_id bigint not null references ingest.runs,
  unique (jurisdiction_id, type, subject, dedupe_key)
);
create index rule_events_detected on core.rule_events (detected_at desc);
create index rule_events_filing on core.rule_events (filing_id);
create index rule_events_rulemaking on core.rule_events (rulemaking_id);
create index rule_events_run on core.rule_events (run_id);

------------------------------------------------------------------------------
-- 9. core: events
------------------------------------------------------------------------------

-- Deduplication lives in this unpartitioned table, because a unique key on the partitioned
-- event table must include detected_at and so cannot stop a repeat (section 19 fix).
create table core.event_keys (
  id bigint generated always as identity primary key,
  bill_id uuid not null references core.bills,
  type text not null check (type in (
    'bill.introduced', 'action.added', 'action.removed', 'stage.changed', 'version.added',
    'sponsor.changed', 'vote.recorded', 'amendment.changed', 'hearing.scheduled', 'hearing.changed',
    'fiscal_note.added', 'bill.enacted', 'bill.vetoed', 'bill.removed',
    'law.effective', 'law.expires',
    -- K-1041 (decision 0911): an organization's lobbying names the bill for the first time in its
    -- session, and organizations signed in on it at a hearing.
    'lobbying.reported', 'testimony.added')),
  dedupe_key text not null,
  unique (bill_id, type, dedupe_key)
);

create table core.bill_events (
  event_id bigint not null references core.event_keys,
  bill_id uuid not null,
  type text not null,
  occurred_on date,                              -- when the legislature acted
  detected_at timestamptz not null default now(),
  payload_version smallint not null default 1,
  payload jsonb not null,
  run_id bigint not null references ingest.runs,
  primary key (event_id, detected_at)
) partition by range (detected_at);
create index bill_events_bill on core.bill_events (bill_id, detected_at desc);
-- Whether a run recorded an event, for the hourly recount of dashboards and voting records
-- (decision 0373).
create index bill_events_run on core.bill_events (run_id);
-- The Followed legislators feed and its new count walk the newest events of the three types it
-- shows (K-437, decision 0495).
create index bill_events_people on core.bill_events (detected_at)
  where type in ('bill.introduced', 'sponsor.changed', 'vote.recorded');

select partman.create_parent(
  p_parent_table := 'core.bill_events',
  p_control := 'detected_at',
  p_interval := '1 month',
  p_premake := 3);
-- Run `call partman.run_maintenance_proc();` daily (pg_cron on Supabase, or the worker's cron) so
-- future partitions exist before they are needed.
-- Where the host preloads pg_cron (Supabase), schedule it here. Elsewhere the worker's cron runs
-- it (infra/cron/crontab). Alembic revision 0002.
do $$
begin
  if current_setting('shared_preload_libraries') ~ '(^|[ ,])pg_cron($|[ ,])' then
    create extension if not exists pg_cron;
    perform cron.schedule('kestrel-partman-maintenance', '17 3 * * *', 'call partman.run_maintenance_proc()');
  end if;
end $$;

-- Write an event only when its key is new. Returns the event id, or null for a repeat.
create or replace function core.record_event(
  p_bill_id uuid, p_type text, p_dedupe_key text, p_occurred_on date, p_payload jsonb, p_run_id bigint)
returns bigint language plpgsql as $$
declare v_id bigint;
begin
  insert into core.event_keys (bill_id, type, dedupe_key)
  values (p_bill_id, p_type, p_dedupe_key)
  on conflict do nothing
  returning id into v_id;
  if v_id is null then
    return null;
  end if;
  insert into core.bill_events (event_id, bill_id, type, occurred_on, payload, run_id)
  values (v_id, p_bill_id, p_type, p_occurred_on, p_payload, p_run_id);
  return v_id;
end $$;

-- Write a rule event only when its key is new. Returns the event id, or null for a repeat.
create or replace function core.record_rule_event(
  p_jurisdiction_id text, p_type text, p_subject text, p_dedupe_key text, p_occurred_on date,
  p_payload jsonb, p_run_id bigint, p_filing_id uuid, p_rulemaking_id uuid)
returns bigint language plpgsql as $$
declare v_id bigint;
begin
  insert into core.rule_events (jurisdiction_id, type, subject, dedupe_key, filing_id,
                                rulemaking_id, occurred_on, payload, run_id)
  values (p_jurisdiction_id, p_type, p_subject, p_dedupe_key, p_filing_id, p_rulemaking_id,
          p_occurred_on, p_payload, p_run_id)
  on conflict do nothing
  returning id into v_id;
  return v_id;
end $$;

-- Follow events (K-944, decision 0845): rule deadline reminders and organization lobbying news.
-- No foreign keys, so adding it locked nothing a load writes.
create table core.follow_events (
  id bigint generated always as identity primary key,
  jurisdiction_id text not null,
  type text not null check (type in (
    'rule.closes_7', 'rule.closes_1', 'rule.effective', 'org.filing', 'org.bill',
    'order.signed', 'order.status', 'law.changed')),
  subject text not null,                         -- a document number, an org id, a report key, an
                                                 -- order's number, or a code part's cite
  dedupe_key text not null,
  occurred_on date,                              -- the deadline, effective, or period date
  detected_at timestamptz not null default now(),
  payload jsonb not null,
  run_id bigint,                                 -- null for the dated rule reminders
  unique (jurisdiction_id, type, subject, dedupe_key)
);
create index follow_events_detected on core.follow_events (detected_at);

-- Written only through this function. It skips a repeat and every backfill run (rules 5 and 26).
create or replace function core.record_follow_event(
  p_jurisdiction_id text, p_type text, p_subject text, p_dedupe_key text, p_occurred_on date,
  p_payload jsonb, p_run_id bigint)
returns bigint language plpgsql as $$
declare v_id bigint;
begin
  if p_run_id is not null
     and exists (select 1 from ingest.runs r where r.id = p_run_id and r.kind = 'backfill') then
    return null;
  end if;
  insert into core.follow_events (jurisdiction_id, type, subject, dedupe_key, occurred_on,
                                  payload, run_id)
  values (p_jurisdiction_id, p_type, p_subject, p_dedupe_key, p_occurred_on, p_payload, p_run_id)
  on conflict do nothing
  returning id into v_id;
  return v_id;
end $$;

-- Which rule and follow events the dispatcher has matched, so each is matched once.
-- Every event up to last_id is matched, so the matcher reads only past it (K-944).
create table ingest.follow_checkpoints (
  source text primary key check (source in ('rule', 'follow')),
  last_id bigint not null
);

create table ingest.follow_matches (
  source text not null check (source in ('rule', 'follow')),
  event_id bigint not null,
  matched_at timestamptz not null default now(),
  primary key (source, event_id)
);

------------------------------------------------------------------------------
-- 10. ml (deferred; tables exist so the web app can read empty results)
------------------------------------------------------------------------------

create table ml.models (
  id uuid primary key default uuid_v7(),
  name text not null,
  version text not null,
  trained_at timestamptz not null,
  train_window daterange,
  metrics jsonb not null default '{}',
  artifact_key text,
  unique (name, version)
);

-- One row per version per embedding model. Each model gets its own index on a cast, for example:
-- create index on ml.version_embeddings using hnsw ((embedding::vector(768)) vector_cosine_ops) where model = 'nomic-embed-text-v1.5';
create table ml.version_embeddings (
  version_id uuid not null references core.bill_versions on delete cascade,
  model text not null,
  dims smallint not null,
  embedding vector not null,
  created_at timestamptz not null default now(),
  primary key (version_id, model),
  check (vector_dims(embedding) = dims)
);

create table ml.bill_features (
  bill_id uuid not null references core.bills,
  as_of date not null,
  feature_version text not null,
  features jsonb not null,
  primary key (bill_id, as_of, feature_version)
);

create table ml.predictions (
  id uuid primary key default uuid_v7(),
  bill_id uuid not null references core.bills,
  model_id uuid not null references ml.models,
  as_of date not null,
  target text not null,                          -- 'advance', 'enact', 'floor_ayes'
  value double precision not null,
  low double precision,
  high double precision,
  top_factors jsonb not null default '[]',
  unique (bill_id, model_id, as_of, target)
);

create table ml.legislator_scores (
  person_id uuid not null references core.people,
  session_id uuid not null references core.sessions,
  model_id uuid not null references ml.models,
  ideal_point double precision,
  std_error double precision,
  party_unity double precision,                  -- section 15 formula
  missed_vote_rate double precision,
  bipartisan_cosponsor_rate double precision,
  primary key (person_id, session_id, model_id)
);

-- K-857, decision 0765. One current vector, independent of the shared-text pass.
create table ml.bill_embeddings (
  bill_id uuid primary key references core.bills on delete cascade,
  version_id uuid not null references core.bill_versions on delete cascade,
  model_version text not null,
  embedding halfvec(384) not null,
  matched_at timestamptz
);
create index bill_embeddings_cosine on ml.bill_embeddings using hnsw (embedding halfvec_cosine_ops);
create index bill_embeddings_unmatched on ml.bill_embeddings (bill_id)
  where matched_at is null;

create table ml.policy_matches (
  bill_id uuid not null references ml.bill_embeddings on delete cascade,
  related_bill_id uuid not null references ml.bill_embeddings on delete cascade,
  same_jurisdiction boolean not null,
  rank smallint not null check (rank between 1 and 10),
  similarity real not null check (similarity between 0.85 and 1),
  computed_at timestamptz not null default now(),
  primary key (bill_id, related_bill_id),
  check (bill_id <> related_bill_id)
);
create index policy_matches_reverse on ml.policy_matches (related_bill_id);

create table ml.bill_similarity (
  bill_a uuid not null references core.bills,
  bill_b uuid not null references core.bills,
  model_id uuid not null references ml.models,
  cosine real not null,
  jaccard real,
  primary key (bill_a, bill_b, model_id),
  check (bill_a < bill_b)
);

create table ml.topic_trends (
  topic_id text not null references core.topics,
  jurisdiction_id text not null references core.jurisdictions,
  week date not null,
  bill_count integer not null,
  z_score double precision,
  primary key (topic_id, jurisdiction_id, week)
);

-- Public dashboards and district maps (K-11, spec section 7), written by kestrel_ml.dashboards.

-- One row per panel of a public dashboard. `scope` is a jurisdiction abbreviation ('wa', 'or', 'us')
-- or a district map key ('wa-lower', 'us-lower-wa').
create table ml.dashboard_panels (
  scope text not null,
  panel text not null check (panel in (
    'makeup', 'pace', 'topics', 'sponsors', 'committees', 'unity', 'district_map', 'summary',
    'bottlenecks', 'passage_time', 'sponsor_success', 'bipartisan')),
  jurisdiction_id text not null references core.jurisdictions,
  session_id uuid references core.sessions,      -- the session the panel counts; null when none is loaded
  computed_at timestamptz not null,
  sources jsonb not null default '[]',           -- [{"adapter": "wa-wslws", "asOf": "..."}], the runs behind the panel
  facts jsonb not null default '{}',             -- words the panel states that are not counts (majority party, day of session)
  primary key (scope, panel)
);

-- Every number a dashboard shows, with the bills (or members) behind it. The id is derived from
-- the figure's key, so its link stays the same across refreshes.
create table ml.dashboard_figures (
  id uuid primary key,
  scope text not null,
  panel text not null,
  chamber_id text references core.chambers,
  grp text not null,                             -- party, session identifier, topic, person, committee, or district id
  label text not null,
  measure text not null check (measure in (
    'seats', 'delegates', 'introduced', 'passed', 'bills', 'sponsored', 'unity', 'unity_votes',
    'enacted', 'enactment_rate', 'acted_7d', 'actions_per_week',
    'median_days', 'multi_sponsor', 'bipartisan_share', 'top_topic', 'share_change',
    'referred', 'reported', 'reported_share', 'waiting', 'passed_share',
    'missed_rate', 'cosponsor_bipartisan', 'polsby_popper', 'residents_per_seat')),
  value double precision not null,
  bill_ids uuid[],                               -- the bills behind the number, latest action first
  person_ids uuid[],                             -- the members behind a seat count
  ord integer not null,
  foreign key (scope, panel) references ml.dashboard_panels on delete cascade,
  unique nulls not distinct (scope, panel, chamber_id, grp, measure),
  check ((bill_ids is null) <> (person_ids is null))
);
create index dashboard_figures_panel on ml.dashboard_figures (scope, panel, ord);
create index dashboard_panels_panel on ml.dashboard_panels (panel); -- the national map (K-51)

-- Every bill figure of a dashboard panel again for one bill-type group (K-453, decision 0509). The
-- "All" group is the panel's own rows in ml.dashboard_figures, so their ids and links stay as they
-- were. Written by kestrel_ml.dashboards in the same statement as the panel's "All" rows; a group
-- with no bills in the panel's session has no rows. Figures that do not count bills (seats, party
-- unity, missed votes, district shape, residents per seat) have no type rows.
create table ml.dashboard_type_figures (
  id uuid primary key,                           -- derived from the figure's key and its bill type
  scope text not null,
  panel text not null,
  bill_type text not null check (bill_type in (
    'bills', 'resolutions', 'joint-resolutions', 'concurrent-resolutions', 'simple-resolutions',
    'memorials')),
  chamber_id text references core.chambers,
  grp text not null,                             -- as in ml.dashboard_figures
  label text not null,
  measure text not null check (measure in (
    'introduced', 'passed', 'bills', 'sponsored', 'enacted', 'enactment_rate', 'acted_7d',
    'actions_per_week', 'median_days', 'multi_sponsor', 'bipartisan_share', 'top_topic',
    'share_change', 'referred', 'reported', 'reported_share', 'waiting', 'passed_share',
    'cosponsor_bipartisan')),
  value double precision not null,
  bill_ids uuid[] not null,                      -- the bills behind the number, latest action first
  ord integer not null,
  foreign key (scope, panel) references ml.dashboard_panels on delete cascade,
  unique nulls not distinct (scope, panel, bill_type, chamber_id, grp, measure)
);
-- The national map's summary figures for one bill type, across every legislature.
create index dashboard_type_figures_summary on ml.dashboard_type_figures (bill_type)
  where panel = 'summary';

-- Each legislature's bills and actions in each of the last 104 weeks, for each bill-type group
-- ("all" and the groups of K-453), for the dashboards map's time slider (K-475, decision 0527). A
-- week is the Monday it starts, in the legislature's own dates (rule 7). A week with nothing in it
-- has no row. Written by kestrel_ml.dashboards with the legislature's panels; the map adds up a
-- From and To range in the browser.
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

-- The national dashboard table in one row (K-188, decision 0278). kestrel_ml.dashboards writes it
-- at the end of each hourly run from ml.national_legislatures(), so /dashboards and the home page
-- read one key instead of six reads over every legislature's panels, figures, and senators.
create table ml.dashboard_national (
  id boolean primary key default true check (id),  -- one row
  payload jsonb not null,                           -- ml.national_legislatures() as of computed_at
  computed_at timestamptz not null
);

-- What legislatures() in apps/web/lib/data/dashboards.ts shapes into the national table: every
-- legislature with its summary panel, the summary figures, every voting chamber, each makeup
-- panel's control and sources, the seats by party, and each state's sitting U.S. senators.
create function ml.national_legislatures() returns jsonb
  language sql stable
  set search_path = pg_catalog
as $$
  select jsonb_build_object(
    'rows', (select coalesce(jsonb_agg(jsonb_build_object(
               'abbr', j.abbr, 'name', j.name, 'title', j.legislature_name, 'kind', j.kind,
               'sessionName', s.name, 'timeZone', j.timezone, 'computedAt', p.computed_at,
               'sources', p.sources, 'facts', p.facts) order by j.name), '[]')
               from core.jurisdictions j
               left join ml.dashboard_panels p on p.scope = j.abbr and p.panel = 'summary'
               left join core.sessions s on s.id = p.session_id
              where j.kind in ('federal', 'state', 'district', 'territory')),
    'figures', (select coalesce(jsonb_agg(jsonb_build_object(
               'scope', f.scope, 'id', f.id, 'chamberId', f.chamber_id, 'grp', f.grp, 'label', f.label,
               'measure', f.measure, 'value', f.value,
               'kind', case when f.bill_ids is null then 'members' else 'bills' end, 'ord', f.ord)
               order by f.scope, f.ord), '[]')
               from ml.dashboard_figures f where f.panel = 'summary'),
    'chambers', (select coalesce(jsonb_agg(jsonb_build_object('abbr', j.abbr, 'id', c.id, 'name', c.name)
               order by j.abbr, case c.kind when 'lower' then 0 when 'upper' then 1 else 2 end, c.id), '[]')
               from core.chambers c join core.jurisdictions j on j.id = c.jurisdiction_id
              where c.kind in ('lower', 'upper', 'unicameral')
                and j.kind in ('federal', 'state', 'district', 'territory')),
    'makeup', (select coalesce(jsonb_agg(jsonb_build_object(
               'scope', p.scope, 'control', p.facts -> 'control', 'computedAt', p.computed_at,
               'sources', p.sources) order by p.scope), '[]')
               from ml.dashboard_panels p where p.panel = 'makeup'),
    'seats', (select coalesce(jsonb_agg(jsonb_build_object(
               'scope', f.scope, 'id', f.id, 'chamberId', f.chamber_id, 'grp', f.grp, 'label', f.label,
               'measure', f.measure, 'value', f.value,
               'kind', case when f.bill_ids is null then 'members' else 'bills' end, 'ord', f.ord)
               order by f.scope, f.ord), '[]')
               from ml.dashboard_figures f
              where f.panel = 'makeup' and f.measure = 'seats' and f.grp <> '*'),
    'senators', (select coalesce(jsonb_agg(z.sen order by z.sen ->> 'abbr', z.sen ->> 'seat'), '[]') from (
               select jsonb_build_object(
                        'abbr', lower(split_part(r.seat_label, ',', 1)), 'id', p.id::text,
                        'name', p.full_name, 'party', r.party, 'seat', r.seat_label,
                        'source', jsonb_build_object('adapter', x.adapter, 'asOf', x.finished_at)) as sen
                 from core.person_roles r join core.people p on p.id = r.person_id
                 left join ingest.runs x on x.id = p.last_run_id
                where r.chamber_id = 'us-upper' and r.seat_label like '%,%'
                  and r.start_date <= current_date and (r.end_date is null or r.end_date > current_date)) z)
  )
$$;

-- The home page's heavy national reads in one row. kestrel_ml.dashboards writes it each hourly
-- run from ml.home_national(), so the home page reads one key instead of scanning every
-- legislature's bill actions and floor votes while a reader waits (AGENTS.md rule 25).
create table ml.dashboard_home (
  id boolean primary key default true check (id),  -- one row
  payload jsonb not null,                           -- ml.home_national() as of computed_at
  computed_at timestamptz not null
);

-- What the home page lists across legislatures (apps/web/app/(public)/(home)/page.tsx), the same
-- reads as recentActionsNational, recentFloorVotesNational and floorVoteCountNational in
-- apps/web/lib/data/public.ts: each bill's newest action in the last `n_days` days by its own
-- legislature's date, at most `n_each` bills from each legislature; the newest `n_votes`
-- floor roll calls with their tallies; and how many floor roll calls there are in all.
create function ml.home_national(n_days int default 7, n_each int default 2,
                                 n_actions int default 12, n_votes int default 6) returns jsonb
  language sql stable
  set search_path = pg_catalog
as $$
  with recent as (
    select a.bill_id, a.acted_on, a.ordinal, a.description, a.last_run_id, j.abbr,
           row_number() over (partition by a.bill_id order by a.acted_on desc, a.ordinal desc) as nth
      from core.bill_actions a
      join core.bills b on b.id = a.bill_id and b.removed_at is null
      join core.jurisdictions j on j.id = b.jurisdiction_id
                               and j.kind in ('state', 'district', 'territory', 'federal')
     where a.removed_at is null
       and a.acted_on > current_date - (n_days + 2)
       and a.acted_on > (now() at time zone j.timezone)::date - n_days
       and a.acted_on <= (now() at time zone j.timezone)::date
  ), ranked as (
    select r.*, row_number() over (partition by r.abbr order by r.acted_on desc, r.bill_id) as k
      from recent r where r.nth = 1
  ), action_rows as (
    select b.id as "billId", b.identifier, coalesce(b.short_title, b.title) as title,
           '/bills/' || j.abbr || '/' || s.identifier || '/' || lower(b.bill_type) || '-' || b.base_number as path,
           x.acted_on as "actedOn", x.description, r.adapter, x.abbr,
           (select max(y.finished_at) from ingest.runs y
             where y.adapter = r.adapter and y.status = 'succeeded'
               and (y.jurisdiction_id = b.jurisdiction_id or y.jurisdiction_id is null)) as "asOf"
      from ranked x
      join core.bills b on b.id = x.bill_id
      join core.jurisdictions j on j.id = b.jurisdiction_id
      join core.sessions s on s.id = b.session_id
      left join ingest.runs r on r.id = x.last_run_id
     where x.k <= n_each
     order by x.acted_on desc, x.abbr, b.identifier
     limit n_actions
  ), newest as (
    select v.id, v.voted_on, v.voted_at, v.day_seq
      from core.chambers ch
      join core.jurisdictions j on j.id = ch.jurisdiction_id
                               and j.kind in ('state', 'district', 'territory', 'federal')
     cross join lateral (
       select v.id, v.voted_on, v.voted_at, v.day_seq from core.votes v
        where v.chamber_id = ch.id and v.committee_id is null and v.record_kind = 'roll_call'
          and v.removed_at is null
        order by v.voted_on desc, v.voted_at desc nulls last, v.day_seq desc nulls last, v.id desc
        limit n_votes) v
     order by v.voted_on desc, v.voted_at desc nulls last, v.day_seq desc nulls last, v.id desc
     limit n_votes
  ), vote_rows as (
    select v.id, v.chamber_id as "chamberId", ch.name as "chamberName", ch.seats as "chamberSeats",
           null::text as "committeeName", v.voted_on as "votedOn", v.motion, v.motion_kind as "motionKind",
           v.threshold, v.record_kind as "recordKind", v.result, v.reported_counts as "reportedCounts",
           v.counts_match as "countsMatch", r.adapter, j.abbr,
           (select max(x.finished_at) from ingest.runs x
             where x.adapter = r.adapter and x.status = 'succeeded'
               and (x.jurisdiction_id = ch.jurisdiction_id or x.jurisdiction_id is null)) as "asOf",
           case when b.classification && array['appointment'] then 'Appointment ' || b.identifier
                when b.classification && array['nomination'] then 'Nomination ' || b.identifier
                else b.identifier end as "billIdentifier",
           case when b.id is null then null else
             '/bills/' || j.abbr || '/' || s.identifier || '/' || lower(b.bill_type) || '-' || b.base_number end as "billPath",
           (select count(*)::int from core.vote_casts c where c.vote_id = v.id and c.position = 'aye') as aye,
           (select count(*)::int from core.vote_casts c where c.vote_id = v.id and c.position = 'nay') as nay,
           (select count(*)::int from core.vote_casts c where c.vote_id = v.id) as casts,
           n.voted_on, n.voted_at, n.day_seq
      from newest n
      join core.votes v on v.id = n.id
      join core.chambers ch on ch.id = v.chamber_id
      join core.jurisdictions j on j.id = ch.jurisdiction_id
      left join core.bills b on b.id = v.bill_id
      left join core.sessions s on s.id = b.session_id
      left join ingest.runs r on r.id = v.last_run_id
  )
  select jsonb_build_object(
    'actions', coalesce((select jsonb_agg(to_jsonb(a) order by a."actedOn" desc, a.abbr, a.identifier)
                           from action_rows a), '[]'::jsonb),
    'votes', coalesce((select jsonb_agg(to_jsonb(v) - 'voted_on' - 'voted_at' - 'day_seq'
                                        order by v.voted_on desc, v.voted_at desc nulls last, v.day_seq desc nulls last, v.id desc)
                         from vote_rows v), '[]'::jsonb),
    'voteTotal', case when (select count(*) from vote_rows) < n_votes then (select count(*) from vote_rows)
                      else (select count(*)::int
                              from core.votes v
                              join core.chambers ch on ch.id = v.chamber_id
                              join core.jurisdictions j on j.id = ch.jurisdiction_id
                             where j.kind in ('state', 'district', 'territory', 'federal')
                               and v.committee_id is null and v.record_kind = 'roll_call'
                               and v.removed_at is null) end
  )
$$;

-- When each dashboard and district map was last counted, so the hourly job recounts a scope only
-- when a run since then may have changed what it reads, or the day has turned (decision 0146).
create table ml.dashboard_refreshes (
  scope text primary key,                        -- a jurisdiction abbreviation or a district map key, as in ml.dashboard_panels
  counted_for date not null,                     -- the day the count was for (the jurisdiction's own date)
  refreshed_at timestamptz not null              -- when the count began; a run finished after it may have changed the inputs
);

-- Each session's bills that are not removed, and the bill types they carry, for the public bill
-- list's totals and type menus. Written by kestrel_ml.dashboards when it recounts the session's
-- legislature (decision 0148).
create table ml.bill_counts (
  session_id uuid primary key,                   -- core.sessions.id (no foreign key: ml rows are rebuilt from core)
  jurisdiction_id text not null,                 -- the session's legislature (core.jurisdictions.id)
  bills integer not null,                        -- bills in the session with removed_at null
  bill_types text[] not null,                    -- distinct classification values of those bills, sorted
  counted_at timestamptz not null,               -- when the count was read
  enacted integer not null default 0             -- those bills with stage 'enacted' (K-587, decision 0616)
);
create index bill_counts_jurisdiction on ml.bill_counts (jurisdiction_id);

-- Each session's bills counted ahead of time by the bill list's cheap filters: origin chamber kind,
-- the bill's whole classification, and stage (K-647). Written only by kestrel_ml.dashboards with the
-- legislature's ml.bill_counts rows, in the same transaction. The bill list sums these rows for a
-- list filtered only by legislature, session, chamber, type, and stage: a type filter is an overlap
-- with the stored classification and the appointment rule (decision 0624) reads it too, so every
-- sum is the live count as of counted_at.
create table ml.bill_facet_counts (
  session_id uuid not null,                      -- core.sessions.id (no foreign key: ml rows are rebuilt from core)
  jurisdiction_id text not null,                 -- the session's legislature (core.jurisdictions.id)
  chamber text,                                  -- the origin chamber's kind ('lower', 'upper', 'unicameral', 'joint'); null with none
  classification text[] not null,                -- the bills' core.bills.classification, as stored
  stage text not null,                           -- the bills' core.bills.stage
  bills integer not null check (bills > 0),      -- live bills (removed_at null) with these values
  counted_at timestamptz not null,               -- when the count was read
  unique nulls not distinct (session_id, chamber, classification, stage)
);
create index bill_facet_counts_jurisdiction on ml.bill_facet_counts (jurisdiction_id);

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

-- Each legislature's bill-list menus kept ahead of time: the most used subjects of its current
-- session, and every person's live sponsorships of its bills. Written by kestrel_ml.dashboards
-- with the legislature's ml.bill_counts rows (K-190, decision 0275).
create table ml.bill_menus (
  jurisdiction_id text primary key,              -- core.jurisdictions.id (no foreign key: ml rows are rebuilt from core)
  session_id uuid,                               -- the current session the subjects count, or null with none
  subjects jsonb not null default '[]',          -- [{"name", "bills"}], the most used subjects of that session, at most 60
  sponsors jsonb not null default '[]',          -- [{"id", "bills", "cosponsored"}], every person with a live sponsorship here
  counted_at timestamptz not null                -- when the counts were read
);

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

-- One district map per chamber (per state for the U.S. House), from core.districts. The map
-- itself draws the districts from PMTiles (K-27, docs/decisions/0082-maplibre-map.md).
create table ml.district_maps (
  map_key text primary key,                      -- 'wa-lower', 'wa-upper', 'us-lower-wa'
  jurisdiction_id text not null references core.jurisdictions,  -- the state on the map
  chamber_id text not null references core.chambers,
  name text not null,                            -- 'Washington, House of Representatives'
  computed_at timestamptz not null,
  bbox double precision[] not null default '{}'  -- west, south, east, north; west < -180 across the 180th meridian
);

-- Each district on a map: who holds each seat, and its figure for each overlay.
create table ml.district_shapes (
  map_key text not null references ml.district_maps on delete cascade,
  district_id uuid not null references core.districts on delete cascade,
  code text not null,
  name text not null,
  seats smallint not null,
  members jsonb not null default '[]',           -- [{"id", "name", "party", "seat"}], the current members
  bbox double precision[] not null default '{}', -- west, south, east, north
  figures jsonb not null default '{}',           -- {"<measure>": {"id", "value", "bills"}}, from ml.dashboard_figures
  type_figures jsonb not null default '{}',      -- {"<bill type>": {"<measure>": {"id", "value", "bills"}}}, from ml.dashboard_type_figures (K-453)
  primary key (map_key, district_id)
);

-- Per-member activity for the people directory (K-50, docs/decisions/0060), written by
-- kestrel_ml.members each hour: the seat it lists, the bills sponsored and cosponsored in every
-- session Kestrel holds, and the latest day of sponsorship or a recorded vote.
create table ml.member_activity (
  person_id uuid primary key references core.people on delete cascade,
  listed_role_id uuid references core.person_roles on delete set null, -- the seat /people lists: the current one, else the last one
  current boolean not null,                      -- false when no seat is current
  sponsored integer not null,                    -- bills the person is prime sponsor of, every session
  cosponsored integer not null,                  -- bills the person cosponsors, every session
  last_sponsored_on date,                        -- the newest sponsorship, any session
  last_voted_on date,                            -- the newest recorded roll call, any session
  last_active_on date,                           -- the later of the two
  computed_at timestamptz not null,
  service_since date                             -- first day of unbroken service in the listed seat's chamber (K-188)
);
-- The former-member listing joins on it, and a deleted role finds its row by it.
create index member_activity_listed_role on ml.member_activity (listed_role_id);

-- Each person's roll calls in one session, counted as the voting record counts them (decision
-- 0039): aye and paired aye as aye, nay and paired nay as nay, every other position as not
-- voting, and a party break as in core.vote_cast_flags. Written by kestrel_ml.members.
create table ml.member_session_votes (
  person_id uuid not null,                       -- core.people.id (no foreign keys: ml rows are rebuilt from core)
  session_id uuid not null,                      -- core.sessions.id
  jurisdiction_id text not null,                 -- the session's legislature, the unit the job recounts
  roll_calls integer not null,                   -- standing roll calls the person has a cast in
  last_voted_on date not null,                   -- the newest of them, which orders the session menu
  aye integer not null,
  nay integer not null,
  not_voting integer not null,
  broke integer not null,                        -- aye or nay against the majority of the person's party on that roll call
  computed_at timestamptz not null,
  primary key (person_id, session_id)
);
create index member_session_votes_jurisdiction on ml.member_session_votes (jurisdiction_id);

-- The roll calls behind member_session_votes.broke, for the voting record's Broke with party filter.
create table ml.member_party_breaks (
  person_id uuid not null,
  session_id uuid not null,
  vote_id uuid not null,                         -- core.votes.id
  jurisdiction_id text not null,
  primary key (person_id, session_id, vote_id)
);
create index member_party_breaks_jurisdiction on ml.member_party_breaks (jurisdiction_id);

-- Each member's party unity in one session and chamber, by the rules of core.party_unity (spec
-- section 15): the standing roll calls where the member voted aye or nay and their party had a
-- majority (eligible), those where they voted with it (with_party), and those where they voted
-- against it (broke_with_party). Written by kestrel_ml.members with ml.member_session_votes; the
-- workspace vote and chamber pages read it instead of the view (K-462, decision 0515).
create table ml.member_party_unity (
  person_id uuid not null,                       -- core.people.id (no foreign keys: ml rows are rebuilt from core)
  session_id uuid not null,                      -- core.sessions.id
  chamber_id text not null,                      -- core.chambers.id of the roll calls
  jurisdiction_id text not null,                 -- the session's legislature, the unit the job recounts
  with_party integer not null,
  eligible integer not null check (eligible > 0),
  broke_with_party integer not null,
  unity numeric generated always as (round(with_party::numeric / eligible, 4)) stored,
  primary key (person_id, session_id, chamber_id)
);
create index member_party_unity_jurisdiction on ml.member_party_unity (jurisdiction_id);

-- Who each sitting member votes most and least like, for the connections explorer (K-958,
-- decision 0860): in the newest session with enough contested floor roll calls, up to five
-- closest members of the chamber, five closest from another party, and three furthest. Contested:
-- at least a tenth of the aye and nay votes on the losing side. `same` of `compared` roll calls
-- where both voted aye or nay. Written by kestrel_ml.members with ml.member_session_votes.
create table ml.member_vote_pairs (
  person_id uuid not null,                       -- core.people.id (no foreign keys: ml rows are rebuilt from core)
  other_id uuid not null,                        -- core.people.id
  session_id uuid not null,                      -- core.sessions.id
  chamber_id text not null,                      -- core.chambers.id both sit in
  jurisdiction_id text not null,                 -- the session's legislature, the unit the job recounts
  same integer not null check (same >= 0),
  compared integer not null check (compared > 0),
  kind text not null check (kind in ('closest', 'cross_party', 'furthest')),
  rank smallint not null check (rank > 0),
  primary key (person_id, session_id, kind, rank),
  check (same <= compared)
);
create index member_vote_pairs_chamber on ml.member_vote_pairs (jurisdiction_id, chamber_id);

-- The members sitting in a chamber when its pairs were last counted (K-958, decision 0860). A
-- member who joins or leaves makes this differ, so the chamber is counted again. One row per
-- chamber, written only when it changes.
create table ml.member_pair_rosters (
  chamber_id text primary key,                   -- core.chambers.id
  jurisdiction_id text not null,
  people uuid[] not null                         -- core.people.id, sorted
);

-- Each member's newest votes against their party in each session, at most eight, on bills only
-- (K-958, decision 0860): the connections explorer lists these. The rest of ml.member_party_breaks
-- has no date, so finding the newest there read every break or walked the session. Written by
-- kestrel_ml.members with ml.member_party_breaks; empty until the first count after the migration.
create table ml.member_newest_breaks (
  person_id uuid not null,                       -- core.people.id (no foreign keys: ml rows are rebuilt from core)
  session_id uuid not null,                      -- core.sessions.id
  voted_on date not null,
  vote_id uuid not null,                         -- core.votes.id
  jurisdiction_id text not null,                 -- the session's legislature, the unit the job recounts
  primary key (person_id, session_id, voted_on, vote_id)
);
create index member_newest_breaks_session on ml.member_newest_breaks (jurisdiction_id, session_id);

create table ml.vote_history_retries (
  jurisdiction_id text primary key,
  attempts integer not null default 1,
  retry_at timestamptz not null
);

create table ml.map_retries (
  scope text primary key,
  attempts integer not null default 1,
  retry_at timestamptz not null
);

-- When the job last recounted each legislature's voting records: the start of that count's
-- transaction. A run for the legislature that finished after it may have changed the casts.
create table ml.member_vote_refreshes (
  jurisdiction_id text primary key,
  refreshed_at timestamptz not null,
  full_at timestamptz,                         -- last sweep of all recent sessions
  history_at timestamptz                       -- last count including archived sessions
);


------------------------------------------------------------------------------
-- 11. app: users, workspaces, membership
------------------------------------------------------------------------------

create table app.users (
  id uuid primary key default uuid_v7(),
  auth_user_id text not null unique, -- the Click account id (auth.users.id in Click's Supabase project)
  email citext not null unique,
  name text,
  created_at timestamptz not null default now(),
  deleted_at timestamptz,
  bill_open text not null default 'page' check (bill_open in ('page', 'panel')), -- a click on a bill opens the full page or the preview (decision 0222)
  avatar_url text check (avatar_url is null or char_length(avatar_url) <= 100000) -- Click OAuth photo or compressed custom upload
);

create table app.workspaces (
  id uuid primary key default uuid_v7(),
  slug citext not null unique,
  name text not null,
  plan text not null default 'public' check (plan in ('public', 'advocate', 'team', 'firm')),
  created_by uuid not null references app.users,
  created_at timestamptz not null default now(),
  deleted_at timestamptz
);

create table app.clients (
  id uuid primary key default uuid_v7(),
  workspace_id uuid not null references app.workspaces,
  name text not null,
  org_id uuid references core.orgs,              -- links a client to its public organization record
  archived_at timestamptz,
  unique (workspace_id, name)
);

create table app.memberships (
  user_id uuid not null references app.users,
  workspace_id uuid not null references app.workspaces,
  role text not null check (role in ('owner', 'admin', 'editor', 'viewer', 'guest')),
  client_id uuid references app.clients,
  joined_at timestamptz not null default now(),
  invited_by uuid references app.users,
  primary key (user_id, workspace_id),
  check ((role = 'guest') = (client_id is not null))
);
create index memberships_ws on app.memberships (workspace_id);

create table app.invitations (
  id uuid primary key default uuid_v7(),
  workspace_id uuid not null references app.workspaces,
  email citext not null,
  role text not null check (role in ('admin', 'editor', 'viewer', 'guest')),
  client_id uuid references app.clients,
  note text,
  token_hash bytea not null unique,              -- SHA-256 of the 32-byte token; the token is never stored
  invited_by uuid not null references app.users,
  created_at timestamptz not null default now(),
  expires_at timestamptz not null default now() + interval '14 days',
  accepted_at timestamptz,
  accepted_by uuid references app.users,
  check ((role = 'guest') = (client_id is not null))
);
create unique index invitations_open on app.invitations (workspace_id, email) where accepted_at is null;

create table app.workspace_domains (
  workspace_id uuid not null references app.workspaces,
  domain citext not null,
  join_role text not null default 'viewer' check (join_role in ('viewer', 'editor')),
  verified_at timestamptz,
  primary key (workspace_id, domain)
);

------------------------------------------------------------------------------
-- 12. app: lists, notes, drafts
------------------------------------------------------------------------------

create table app.watchlists (
  id uuid primary key default uuid_v7(),
  workspace_id uuid not null references app.workspaces,
  client_id uuid references app.clients,         -- a client folder; null = firm-wide
  name text not null,
  saved_filter jsonb,                            -- null = manual list
  created_by uuid not null references app.users,
  created_at timestamptz not null default now(),
  archived_at timestamptz
);
create index watchlists_ws on app.watchlists (workspace_id);

create table app.watchlist_items (
  id uuid primary key default uuid_v7(),
  workspace_id uuid not null references app.workspaces,
  watchlist_id uuid not null references app.watchlists on delete cascade,
  bill_id uuid not null references core.bills,
  priority smallint not null default 2 check (priority between 1 and 3),
  client_id uuid references app.clients,
  assignee_id uuid references app.users,
  added_by uuid not null references app.users,
  added_at timestamptz not null default now(),
  unique (watchlist_id, bill_id)
);
create index watchlist_items_ws_bill on app.watchlist_items (workspace_id, bill_id);
create index watchlist_items_client on app.watchlist_items (workspace_id, client_id);

create table app.notes (
  id uuid primary key default uuid_v7(),
  workspace_id uuid not null references app.workspaces,
  bill_id uuid references core.bills,
  person_id uuid references core.people,         -- notes on a legislator (section 8)
  client_id uuid references app.clients,
  author_id uuid not null references app.users,
  body text not null,
  visibility text not null default 'workspace' check (visibility in ('workspace', 'author')),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  check (num_nonnulls(bill_id, person_id) = 1)
);
create index notes_ws_bill on app.notes (workspace_id, bill_id);

create table app.amendment_drafts (
  id uuid primary key default uuid_v7(),
  workspace_id uuid not null references app.workspaces,
  bill_version_id uuid not null references core.bill_versions, -- the base text
  client_id uuid references app.clients,
  title text not null,
  status text not null default 'drafting' check (status in ('drafting', 'review', 'client', 'sent')),
  sections jsonb not null default '{}',          -- edited text keyed by core.bill_version_sections.id
  effect text,
  author_id uuid not null references app.users,
  updated_at timestamptz not null default now(), -- optimistic lock (section 16)
  created_at timestamptz not null default now()
);
create index amendment_drafts_ws on app.amendment_drafts (workspace_id);

-- A position on a bill, held per client (K-88; decisions 0141 and 0143). One row per item and
-- client; a null client_id is the workspace's own position. A missing row reads as monitor. The
-- two conditional grades carry the condition in words and an optional amendment draft. A
-- position is flagged for review when the bill has a newer live version than bill_version_id;
-- nothing changes it automatically. Every change is written to app.audit_log by the web app.
create table app.positions (
  id uuid primary key default uuid_v7(),
  workspace_id uuid not null references app.workspaces,
  bill_id uuid not null references core.bills,
  client_id uuid references app.clients,
  grade text not null check (grade in ('strong_support', 'support', 'support_if_amended', 'neutral',
    'concerns', 'oppose_unless_amended', 'oppose', 'strong_oppose', 'monitor')),
  reason text,
  condition text,
  draft_id uuid references app.amendment_drafts on delete set null,
  tags text[] not null,                          -- the workspace's own tags, such as 'Priority'
  notes text,
  bill_version_id uuid references core.bill_versions on delete set null, -- the version it applies to
  set_by uuid not null references app.users,
  set_at timestamptz not null default now(),
  -- One position per bill and client in a workspace (decision 0141), whichever lists track it.
  unique nulls not distinct (workspace_id, bill_id, client_id),
  constraint positions_condition_check check (
    grade in ('support_if_amended', 'oppose_unless_amended') or (condition is null and draft_id is null))
);

create table app.draft_revisions (
  id bigint generated always as identity primary key,
  workspace_id uuid not null references app.workspaces,
  draft_id uuid not null references app.amendment_drafts on delete cascade,
  section_id uuid not null references core.bill_version_sections,
  body text not null,
  author_id uuid not null references app.users,
  created_at timestamptz not null default now()
);
create index draft_revisions_draft on app.draft_revisions (draft_id, created_at);

create table app.draft_comments (
  id uuid primary key default uuid_v7(),
  workspace_id uuid not null references app.workspaces,
  draft_id uuid not null references app.amendment_drafts on delete cascade,
  author_id uuid not null references app.users,
  body text not null,
  created_at timestamptz not null default now()
);

------------------------------------------------------------------------------
-- 13. app: alerts, reports
------------------------------------------------------------------------------

create table app.slack_connections (
  id uuid primary key default uuid_v7(),
  workspace_id uuid not null references app.workspaces,
  channel_name text not null,
  webhook_url_encrypted bytea not null,          -- encrypted with a key from the secret store
  added_by uuid not null references app.users,
  created_at timestamptz not null default now(),
  disabled_at timestamptz
);

create table app.alert_rules (
  id uuid primary key default uuid_v7(),
  workspace_id uuid not null references app.workspaces,
  user_id uuid not null references app.users,
  scope jsonb not null,                          -- {"bills":[...]} | {"watchlists":[...]} | {"client":...} | {"filter":{...}} | {"jurisdictions":[...]}
  min_priority smallint check (min_priority between 1 and 3),
  event_types text[] not null,
  channel text not null check (channel in ('email', 'slack', 'in_app')),
  slack_connection_id uuid references app.slack_connections,
  cadence text not null check (cadence in ('instant', 'hourly', 'daily')),
  paused_at timestamptz,
  created_at timestamptz not null default now(),
  check ((channel = 'slack') = (slack_connection_id is not null))
);
create index alert_rules_ws on app.alert_rules (workspace_id) where paused_at is null;

-- The dispatcher writes these through the kestrel_ingest role; users read their own.
create table app.deliveries (
  id bigint generated always as identity primary key,
  workspace_id uuid not null references app.workspaces,
  rule_id uuid not null references app.alert_rules on delete cascade,
  user_id uuid not null references app.users,
  event_id bigint not null references core.event_keys,
  channel text not null check (channel in ('email', 'slack', 'in_app')),
  status text not null default 'pending' check (status in ('pending', 'sent', 'failed', 'suppressed')),
  attempts smallint not null default 0,
  sent_at timestamptz,
  read_at timestamptz,                           -- in-app bell
  last_error text,
  created_at timestamptz not null default now(),
  next_attempt_at timestamptz,                   -- a failed send waits until then (null = due now)
  message_id text,                               -- the email provider's id for a sent message
  unique (user_id, event_id, channel)
);
create index deliveries_pending on app.deliveries (channel, created_at) where status = 'pending';
create index deliveries_inbox on app.deliveries (user_id, created_at desc) where channel = 'in_app';
create index deliveries_history on app.deliveries (user_id, workspace_id, created_at desc, event_id desc);

-- Every rule that matched a delivery (K-716, decision 0696): deliveries.rule_id names one, the
-- fastest cadence's; this names them all, for the alert history. The dispatcher writes it.
create table app.delivery_rules (
  delivery_id bigint not null references app.deliveries on delete cascade,
  rule_id uuid not null references app.alert_rules on delete cascade,
  workspace_id uuid not null references app.workspaces,
  user_id uuid not null references app.users,
  primary key (delivery_id, rule_id)
);
create index delivery_rules_rule on app.delivery_rules (rule_id, delivery_id);

create table app.email_suppressions (
  email citext primary key,
  reason text not null check (reason in ('bounce', 'complaint', 'unsubscribe_all')),
  created_at timestamptz not null default now()
);

create table app.reports (
  id uuid primary key default uuid_v7(),
  workspace_id uuid not null references app.workspaces,
  client_id uuid references app.clients,
  name text not null,
  kind text not null,                            -- template name
  params jsonb not null,
  format text not null check (format in ('pdf', 'docx', 'csv')),
  schedule text,                                 -- cron in the workspace's time zone; null = on demand
  shared_with_client boolean not null default false,
  created_by uuid not null references app.users,
  created_at timestamptz not null default now()
);

create table app.report_runs (
  id uuid primary key default uuid_v7(),
  workspace_id uuid not null references app.workspaces,
  report_id uuid not null references app.reports on delete cascade,
  job_id bigint,                                 -- ingest.jobs id
  status text not null default 'queued' check (status in ('queued', 'running', 'done', 'failed')),
  object_key text,
  created_at timestamptz not null default now(),
  finished_at timestamptz,
  -- K-16 (decision 0021). input: what the web app hands the worker, such as an amendment draft's
  -- snapshot for the Word export (the worker cannot read drafts). scheduled_for: the schedule slot
  -- of a scheduled run, one run per slot.
  input jsonb,
  scheduled_for timestamptz,
  requested_by uuid references app.users,
  last_error text,
  render_ms integer,
  unique (report_id, scheduled_for)
);

------------------------------------------------------------------------------
-- 14. app: billing (Stripe), audit
------------------------------------------------------------------------------

-- Precomputed pipeline panel (section 7). Written by a kestrel_ingest job, read under row-level security.
create table app.ws_pipeline (
  workspace_id uuid not null references app.workspaces,
  client_id uuid references app.clients,
  stage text not null,
  position text not null,
  bill_count integer not null,
  moved_this_week integer not null,
  refreshed_at timestamptz not null,
  bill_ids uuid[] not null,                              -- the bills behind bill_count (K-16)
  moved_bill_ids uuid[] not null,                        -- the bills behind moved_this_week
  unique nulls not distinct (workspace_id, client_id, stage, position)
);

-- The pipeline as it stood each day (K-242, decision 0318): one row per workspace, client (null =
-- bills on items with no client), day, stage, and position, with the bills behind the count. The
-- insights job writes one snapshot a day, on its first run after midnight in Washington time, and
-- keeps two years. Read under row-level security like ws_pipeline.
create table app.ws_pipeline_daily (
  workspace_id uuid not null references app.workspaces,
  client_id uuid references app.clients on delete cascade,
  day date not null,                             -- Washington's date at the snapshot (decision 0114)
  stage text not null,
  position text not null,
  bill_count integer not null,
  bill_ids uuid[] not null,
  computed_at timestamptz not null,
  constraint ws_pipeline_daily_key unique nulls not distinct (workspace_id, client_id, day, stage, position)
);
create index ws_pipeline_daily_day on app.ws_pipeline_daily (workspace_id, day);

-- The other workspace dashboard panels (section 7; K-16, decision 0021): one row per workspace,
-- client (null = bills on items with no client), and panel, with the as-of time and sources of
-- the panel and, for the list panels, the rows and their bill ids. Written by the kestrel_ingest
-- insights job, read under row-level security.
create table app.ws_panels (
  workspace_id uuid not null references app.workspaces,
  client_id uuid references app.clients on delete cascade,
  panel text not null check (panel in ('pipeline', 'this_week', 'movers', 'scoreboard', 'stale', 'states', 'fiscal',
    'attention', 'cutoffs', 'districts', 'votes', 'sponsors', 'team', 'allies')),
  rows jsonb not null default '[]',
  sources jsonb not null default '[]',           -- [{"adapter": ..., "as_of": ...}]
  computed_at timestamptz not null,
  unique nulls not distinct (workspace_id, client_id, panel)
);

-- The workspace district map (K-239, decision 0315): one row per client (null = the workspace's
-- own holder), map layer, district, and current member with a nonzero figure, with the tracked
-- bills behind each figure. Written by the kestrel_ingest insights job, read under row-level
-- security like ws_panels.
create table app.ws_district_figures (
  workspace_id uuid not null references app.workspaces,
  client_id uuid references app.clients on delete cascade,
  layer text not null check (layer in ('congress', 'upper', 'lower')),  -- the tile layer
  district_id uuid not null,                     -- core.districts, the tile feature id
  person_id uuid not null,                       -- core.people, the member in that seat
  abbr text not null,                            -- the state the district is in
  sponsored uuid[] not null,                     -- tracked bills they sponsor or cosponsor
  prime uuid[] not null,                         -- ... as the primary sponsor
  gatekeeper uuid[] not null,                    -- tracked open bills held in a committee they sit on
  chair uuid[] not null,                         -- ... as its chair or vice chair
  with_us uuid[] not null,                       -- their latest Aye or Nay went with the position
  against_us uuid[] not null,                    -- ... or against it
  computed_at timestamptz not null,
  constraint ws_district_figures_key unique nulls not distinct (workspace_id, client_id, layer, district_id, person_id)
);
create index ws_district_figures_layer on app.ws_district_figures (workspace_id, layer, abbr);

create table app.billing (
  workspace_id uuid primary key references app.workspaces,
  stripe_customer_id text not null unique,
  stripe_subscription_id text unique,
  status text not null check (status in ('trialing', 'active', 'past_due', 'canceled', 'incomplete', 'invoiced')),
  seats integer,
  current_period_end timestamptz,
  updated_at timestamptz not null default now()
);

create table app.stripe_events (
  id text primary key,                           -- Stripe event id; a replay hits this key and stops
  type text not null,
  received_at timestamptz not null default now(),
  processed_at timestamptz
);

create table app.audit_log (
  id bigint generated always as identity primary key,
  workspace_id uuid not null references app.workspaces,
  actor_id uuid references app.users,            -- null for system actions (Stripe, domain join)
  action text not null,                          -- 'position.changed', 'member.removed', ...
  target_type text not null,
  target_id text not null,
  before jsonb,
  after jsonb,
  at timestamptz not null default now()
);
create index audit_log_ws on app.audit_log (workspace_id, at desc);

-- Legislators a workspace follows (K-33, decision 0040; an owner decision, 2026-11-22). Like a
-- list's bills, a follow belongs to the workspace, and its feed is the person's sponsorships and
-- roll call votes.
create table app.follows (
  id uuid primary key default uuid_v7(),
  workspace_id uuid not null references app.workspaces,
  person_id uuid not null references core.people,
  added_by uuid not null references app.users,
  added_at timestamptz not null default now(),
  unique (workspace_id, person_id)
);

-- Followed rules and organizations, rulemakings on lists, and their alerts (K-944, decision 0845).
create table app.rule_follows (
  id uuid primary key default uuid_v7(),
  workspace_id uuid not null references app.workspaces,
  kind text not null constraint rule_follows_kind_check check (kind = ANY (ARRAY['rulemaking'::text, 'chapter'::text, 'agency'::text, 'org'::text, 'lobbyist'::text, 'orders'::text, 'law'::text])),
  target text not null constraint rule_follows_target_check check (char_length(target) BETWEEN 1 AND 200),
  added_by uuid not null references app.users,
  added_at timestamptz not null default now(),
  constraint rule_follows_target_key unique (workspace_id, kind, target)
);

create table app.watchlist_rules (
  id uuid primary key default uuid_v7(),
  workspace_id uuid not null references app.workspaces,
  watchlist_id uuid not null references app.watchlists on delete cascade,
  target text not null,
  client_id uuid references app.clients,
  assignee_id uuid references app.users,
  position text not null default 'monitor' constraint watchlist_rules_position_check check ("position" = ANY (ARRAY['strong_support'::text, 'support'::text, 'support_if_amended'::text, 'neutral'::text, 'concerns'::text, 'oppose_unless_amended'::text, 'oppose'::text, 'strong_oppose'::text, 'monitor'::text])),
  note text constraint watchlist_rules_note_check check (note IS NULL OR char_length(note) <= 2000),
  added_by uuid not null references app.users,
  added_at timestamptz not null default now(),
  constraint watchlist_rules_target_key unique (watchlist_id, target)
);
create index watchlist_rules_ws on app.watchlist_rules (workspace_id, target);

create table app.rule_deliveries (
  id bigint generated always as identity primary key,
  workspace_id uuid not null references app.workspaces,
  rule_id uuid not null references app.alert_rules on delete cascade,
  user_id uuid not null references app.users,
  source text not null constraint rule_deliveries_source_check check (source = ANY (ARRAY['rule'::text, 'follow'::text])),
  event_id bigint not null,
  channel text not null constraint rule_deliveries_channel_check check (channel = ANY (ARRAY['email'::text, 'slack'::text, 'in_app'::text])),
  title text not null,
  detail text not null,
  types text[] not null,
  path text not null,
  occurred_on date,
  status text not null default 'pending' constraint rule_deliveries_status_check check (status = ANY (ARRAY['pending'::text, 'sent'::text, 'failed'::text, 'suppressed'::text])),
  attempts smallint not null default 0,
  next_attempt_at timestamptz,
  sent_at timestamptz,
  read_at timestamptz,
  last_error text,
  message_id text,
  created_at timestamptz not null default now(),
  constraint rule_deliveries_once unique (user_id, source, event_id, channel)
);
create index rule_deliveries_due on app.rule_deliveries (coalesce(next_attempt_at, created_at))
  where status = 'pending' and channel <> 'in_app';
create index rule_deliveries_due_rule on app.rule_deliveries (rule_id)
  where status = 'pending' and channel <> 'in_app';
create index rule_deliveries_inbox on app.rule_deliveries (user_id, created_at desc nulls last) where channel = 'in_app';
create index rule_deliveries_history on app.rule_deliveries (user_id, workspace_id, created_at desc, source desc, event_id desc);
create index rule_deliveries_rule on app.rule_deliveries (rule_id);

-- When one user last looked at a bill or a folder ("new since you last looked", design spec
-- section 1). target_id is the bill, list, or client id, and the workspace's own id for
-- 'workspace' (All tracked bills) and 'people' (Followed legislators).
create table app.seen_marks (
  user_id uuid not null references app.users,
  workspace_id uuid not null references app.workspaces,
  kind text not null check (kind in ('workspace', 'list', 'client', 'bill', 'people')),
  target_id uuid not null,
  seen_at timestamptz not null default now(),
  primary key (user_id, workspace_id, kind, target_id)
);
create index seen_marks_ws on app.seen_marks (workspace_id);

-- Bill view history (K-159, decision 0251): one row per visit by one user to one bill in one
-- workspace, from the workspace bill page or the public bill page. A reload within the visit
-- window moves viewed_at forward instead of adding a row. Kept until the user clears it.
create table app.bill_views (
  id uuid primary key default uuid_v7(),
  user_id uuid not null references app.users,
  workspace_id uuid not null references app.workspaces,
  bill_id uuid not null references core.bills on delete cascade,
  surface text not null check (surface in ('workspace', 'public')),
  viewed_at timestamptz not null default now()
);
create index bill_views_user on app.bill_views (workspace_id, user_id, viewed_at);
create index bill_views_bill on app.bill_views (workspace_id, bill_id, viewed_at);

-- Saved views and calendar feeds (K-940, decision 0841). A saved view names the filters of a bill
-- list or the bills index; it is its maker's until shared with the workspace. A calendar feed is
-- one member's subscription to the workspace's tracked hearings; only the token's SHA-256 is kept.
create table app.saved_views (
  id uuid primary key default uuid_v7(),
  workspace_id uuid not null references app.workspaces,
  created_by uuid not null references app.users,
  name text not null,
  scope text not null,
  list_id uuid references app.watchlists on delete cascade,
  query text not null,
  shared boolean not null default false,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  constraint saved_views_maker_name unique nulls not distinct (workspace_id, created_by, scope, list_id, name),
  constraint saved_views_scope_check check (scope = any (array['list'::text, 'bills'::text, 'topics'::text])),
  constraint saved_views_list_check check ((scope = 'list') = (list_id is not null)),
  constraint saved_views_name_check check (char_length(name) between 1 and 60),
  constraint saved_views_query_check check (char_length(query) <= 1000)
);
create index saved_views_ws_scope on app.saved_views (workspace_id, scope, list_id);

create table app.calendar_feeds (
  id uuid primary key default uuid_v7(),
  workspace_id uuid not null references app.workspaces,
  user_id uuid not null references app.users,
  token_hash text not null,
  created_at timestamptz not null default now(),
  revoked_at timestamptz,
  constraint calendar_feeds_token_hash_key unique (token_hash),
  constraint calendar_feeds_hash_check check (token_hash ~ '^[0-9a-f]{64}$')
);
create index calendar_feeds_member on app.calendar_feeds (workspace_id, user_id);
create unique index calendar_feeds_live_one on app.calendar_feeds (workspace_id, user_id) where revoked_at is null;

-- Workspace notes on bill text (K-194, decision 0282): one note on one place in one version of a
-- bill's text, made from the version comparison. The place is the printed page and line where the
-- version prints them, and the words the note was placed on (quote) for a version without them.
-- Members other than client guests read them; editors add them and delete their own, and owners
-- and admins delete any. Never shown on a public page.
create table app.text_annotations (
  id uuid primary key default uuid_v7(),
  workspace_id uuid not null references app.workspaces,
  bill_id uuid not null references core.bills on delete cascade,
  version_id uuid not null references core.bill_versions on delete cascade,
  page smallint,
  line smallint,
  quote text,
  author_id uuid not null references app.users,
  body text not null,
  created_at timestamptz not null default now(),
  constraint text_annotations_line_check check ((page is null) = (line is null)),
  constraint text_annotations_anchor_check check (page is not null or quote is not null),
  constraint text_annotations_body_check check (length(body) >= 1 and length(body) <= 2000),
  constraint text_annotations_quote_check check (quote is null or length(quote) <= 300)
);
create index text_annotations_ws_bill on app.text_annotations (workspace_id, bill_id);

-- The lobbying activity log (K-63, spec section 18 B2, decision 0247). A lobbyist logs contacts
-- and expenses against a client (the L-2's employer) and a bill or subject; at period end the web
-- app fills the Washington PDC L-2 fields from these rows, and the user files the report. A null
-- client is an expense from the lobbyist's own funds, which the L-2 takes only under Personal
-- expenses. activity_on is the day in the jurisdiction's time zone (AGENTS.md rule 7).
create table app.lobby_activity (
  id uuid primary key default uuid_v7(),
  workspace_id uuid not null references app.workspaces,
  lobbyist_id uuid not null references app.users,  -- whose L-2 the row goes on
  client_id uuid references app.clients,
  activity_on date not null,
  contact text,                                    -- the lawmaker, committee, or agency lobbied
  bill_id uuid references core.bills,
  subject text,                                    -- the subject or issue, required with no bill
  expense_kind text check (expense_kind in ('compensation', 'subcontractor', 'personal', 'entertainment',
                                            'election', 'direct', 'grassroots')),
  amount_cents bigint check (amount_cents >= 0),
  description text,
  place text,                                      -- entertainment: the place's name and city
  attendees text,                                  -- entertainment: who attended and each one's share
  created_by uuid not null references app.users,
  created_at timestamptz not null default now(),
  check ((expense_kind is null) = (amount_cents is null)),
  check (client_id is not null or expense_kind = 'personal'),
  check (bill_id is not null or subject is not null or expense_kind is not null)
);
create index lobby_activity_ws_on on app.lobby_activity (workspace_id, activity_on);

-- "Mark filed" (K-243, decision 0320): one lobbyist's L-2 for one month was filed with the state,
-- on filed_on. Kestrel never files; a member records that they did. period is the month's first day.
create table app.lobby_filings (
  workspace_id uuid not null references app.workspaces,
  lobbyist_id uuid not null references app.users,
  period date not null check (extract(day from period) = 1),
  filed_on date not null,
  marked_by uuid not null references app.users,
  marked_at timestamptz not null default now(),
  primary key (workspace_id, lobbyist_id, period),
  check (filed_on >= period)
);

-- The inbox bot and the Slack app (K-78, decision 0090). A channel identity links one address
-- or Slack user to a member of one workspace. external_id is the email address in lower case, or
-- '<Slack team id>:<Slack user id>'. The bot answers only a verified identity of a current member.
-- Row-level security is on but not forced: app.bot_senders() reads this table as its owner,
-- before any user is known, the way the policy helpers read app.memberships.
create table app.channel_identities (
  id uuid primary key default uuid_v7(),
  workspace_id uuid not null references app.workspaces,
  user_id uuid not null references app.users,
  provider text not null check (provider in ('email', 'slack')),
  external_id text not null,
  verified_at timestamptz,                       -- null until the link is verified
  created_at timestamptz not null default now(),
  constraint channel_identities_member_key unique (workspace_id, user_id, provider, external_id),
  constraint channel_identities_email_lower check (provider <> 'email' or external_id = lower(external_id))
);
-- One verified owner of an address per workspace; the sender lookup reads this index.
create unique index channel_identities_verified on app.channel_identities (provider, external_id, workspace_id)
  where verified_at is not null;

-- One row per command the bot read. The unique external message id (an email's Message-ID, a
-- Slack event_id) makes a replayed webhook a no-op. raw_input is cleared 30 days after
-- received_at by the insights job (decision 0090, question 4). parser 'model' rows count against
-- the sender's daily language model limit (AGENTS.md rule 18). An unknown sender writes no row.
create table app.bot_messages (
  id uuid primary key default uuid_v7(),
  workspace_id uuid not null references app.workspaces,
  user_id uuid not null references app.users,
  identity_id uuid references app.channel_identities on delete set null,
  channel text not null check (channel in ('email', 'slack')),
  external_message_id text not null,
  raw_input text,
  intent jsonb,                                  -- the parsed command, as lib/bot/command-parser.ts gives it
  parser text not null check (parser in ('regex', 'model', 'none')),
  status text not null check (status in ('success', 'failed', 'unauthorized', 'ambiguous')),
  error text,
  received_at timestamptz not null default now(),
  unique (channel, external_message_id)
);
create index bot_messages_model_use on app.bot_messages (user_id, received_at) where parser = 'model';
create index bot_messages_raw_input on app.bot_messages (received_at) where raw_input is not null;

-- Bring-your-own-model answers (K-700, decision 0681). ai_outputs is the shared cache, one row per
-- distinct answer (cache_key, the SHA-256 of the text, the preset and its version, the provider,
-- the model, and the parameters). A key's answer (mode byok) is public once done; an on-device
-- answer stays private to its owner. A pending row is a claim: one request calls the provider
-- while others wait for its answer.
-- An answer is about one subject (K-725, decision 0702): a bill version (bill_id and version_id,
-- the default kind), or a person, committee, roll call, dashboard, trend, district map, or a
-- workspace's insights (subject_id, with the hash and as-of time of the facts it was written
-- from). Only workspace insights hold workspace data: those rows have workspace_id (and client_id
-- for a client's brief), and the policies check app.memberships (rule 15). The log has no
-- workspace data: its policies check the signed-in user.
create table app.ai_outputs (
  id uuid primary key default uuid_v7(),
  cache_key text not null constraint ai_outputs_cache_key_key unique
    constraint ai_outputs_cache_key_check check (cache_key ~ '^[0-9a-f]{64}$'),
  bill_id uuid constraint ai_outputs_bill_id_fkey references core.bills on delete cascade,
  version_id uuid constraint ai_outputs_version_id_fkey references core.bill_versions on delete cascade,
  compare_version_id uuid constraint ai_outputs_compare_version_id_fkey references core.bill_versions on delete cascade,
  task text not null constraint ai_outputs_task_check
    check (task in ('summary', 'changed', 'affects', 'money_dates', 'vote_outlook',
      'person_profile', 'person_votes', 'person_priorities', 'committee_profile', 'committee_agenda', 'vote_explain',
      'dashboard_overview', 'dashboard_panel', 'trend_moved', 'map_read', 'map_district', 'ws_brief', 'ws_panel',
      'ws_moved')),
  audience text not null constraint ai_outputs_audience_check
    check (audience in ('lobbyist', 'staff', 'advocate', 'journalist', 'public', 'high_school', 'middle_school')),
  length text not null constraint ai_outputs_length_check check (length in ('one_sentence', 'words_100', 'words_250', 'sections')),
  format text not null constraint ai_outputs_format_check check (format in ('paragraph', 'bullets', 'qa', 'table')),
  language text not null constraint ai_outputs_language_check check (language in ('en', 'es')),
  preset_version text not null,
  provider text not null constraint ai_outputs_provider_check
    check (provider in ('anthropic', 'openai', 'gemini', 'openrouter', 'on_device')),
  mode text not null constraint ai_outputs_mode_check check (mode in ('byok', 'on_device')),
  model text not null,                           -- the exact model id the provider returned
  params jsonb not null default '{}'::jsonb,     -- temperature, max_tokens
  prompt_template text not null,                 -- the rendered prompt with a placeholder for the text
  text_sha256 text not null constraint ai_outputs_text_sha256_check check (text_sha256 ~ '^[0-9a-f]{64}$'),
  input_chars integer not null,                  -- characters of bill text sent
  text_chars integer not null,                   -- characters of bill text stored
  truncated boolean not null default false,
  input_tokens integer,                          -- null when the provider reports none
  output_tokens integer,
  ms_first_token integer,
  ms_total integer,
  finish_reason text,
  checks jsonb not null default '{}'::jsonb,     -- what the output checks found; the body is never edited
  body text not null default '' constraint ai_outputs_body_check check (char_length(body) <= 100000),
  status text not null constraint ai_outputs_status_check check (status in ('pending', 'done', 'failed')),
  claimed_at timestamptz,
  visibility text not null constraint ai_outputs_visibility_check check (visibility in ('public', 'private', 'workspace')),
  owner_user_id uuid constraint ai_outputs_owner_user_id_fkey references app.users on delete cascade,
  served_count integer not null default 0,
  last_served_at timestamptz,
  created_at timestamptz not null default now(),
  subject_kind text not null default 'bill_version' constraint ai_outputs_subject_kind_check
    check (subject_kind in ('bill_version', 'person', 'committee', 'vote', 'dashboard', 'trend', 'district_map', 'ws_insights')),
  subject_id text constraint ai_outputs_subject_id_check
    check (subject_id is null or (char_length(subject_id) >= 1 and char_length(subject_id) <= 200)),
  facts_sha256 text constraint ai_outputs_facts_sha256_check check (facts_sha256 is null or facts_sha256 ~ '^[0-9a-f]{64}$'),
  facts_as_of timestamptz,                       -- the newest as-of time behind the facts
  workspace_id uuid constraint ai_outputs_workspace_id_fkey references app.workspaces on delete cascade,
  client_id uuid constraint ai_outputs_client_id_fkey references app.clients on delete cascade,
  facts jsonb,                                   -- [{text, href}] as the model saw them (K-727); null for a bill
  -- A key's answer has no owner; an on-device answer always has one. Either may be a workspace's.
  constraint ai_outputs_owner_check check (
    (mode = 'byok' and provider <> 'on_device' and visibility in ('public', 'workspace') and owner_user_id is null)
    or (mode = 'on_device' and provider = 'on_device' and visibility in ('private', 'workspace') and owner_user_id is not null)),
  constraint ai_outputs_pending_check check (status <> 'pending' or claimed_at is not null),
  -- A bill version is named by its bill and version; every other subject by its id and facts.
  constraint ai_outputs_subject_check check (
    (subject_kind = 'bill_version' and bill_id is not null and version_id is not null and subject_id is null)
    or (subject_kind <> 'bill_version' and bill_id is null and version_id is null and compare_version_id is null
        and subject_id is not null and facts_sha256 is not null)),
  -- Workspace insights, and only they, are workspace answers.
  constraint ai_outputs_workspace_check check (
    (visibility = 'workspace' and workspace_id is not null and subject_kind = 'ws_insights')
    or (visibility <> 'workspace' and workspace_id is null and client_id is null and subject_kind <> 'ws_insights'))
);
create index ai_outputs_lookup on app.ai_outputs (version_id, task, audience, length, format, language, created_at)
  where status = 'done';
create index ai_outputs_owner on app.ai_outputs (owner_user_id) where owner_user_id is not null;
create index ai_outputs_subject on app.ai_outputs (subject_kind, subject_id, task, audience, length, format, language, created_at)
  where status = 'done';

-- One row per generation attempt, a key test, or a stored on-device answer. Read only by its own
-- user; counts toward the daily limit (AGENTS.md rule 18). Never holds a key or any text.
create table app.ai_generations (
  id uuid primary key default uuid_v7(),
  user_id uuid not null constraint ai_generations_user_id_fkey references app.users on delete cascade,
  output_id uuid constraint ai_generations_output_id_fkey references app.ai_outputs on delete set null,
  provider text not null constraint ai_generations_provider_check
    check (provider in ('anthropic', 'openai', 'gemini', 'openrouter', 'on_device')),
  model text not null,
  task text not null constraint ai_generations_task_check
    check (task in ('summary', 'changed', 'affects', 'money_dates', 'vote_outlook',
      'person_profile', 'person_votes', 'person_priorities', 'committee_profile', 'committee_agenda', 'vote_explain',
      'dashboard_overview', 'dashboard_panel', 'trend_moved', 'map_read', 'map_district', 'ws_brief', 'ws_panel',
      'ws_moved', 'key_test', 'assistant_turn', 'topic_law')),
  status text not null constraint ai_generations_status_check check (status in ('done', 'failed', 'limited', 'rejected')),
  error_kind text constraint ai_generations_error_kind_check check (error_kind is null or error_kind in
    ('key_rejected', 'provider_limited', 'provider_error', 'aborted', 'limit_reached', 'no_text', 'interrupted')),
  ms_total integer,
  input_tokens integer,
  output_tokens integer,
  created_at timestamptz not null default now(),
  subject_kind text constraint ai_generations_subject_kind_check check (subject_kind is null or subject_kind in
    ('bill_version', 'person', 'committee', 'vote', 'dashboard', 'trend', 'district_map', 'ws_insights'))
);
create index ai_generations_user on app.ai_generations (user_id, created_at, id);
create index ai_generations_output on app.ai_generations (output_id) where output_id is not null;

-- The law on any topic, compared state by state (K-1082, decision 0940). topic_laws holds one topic's
-- plan (its questions, their answers and the words its law is looked up by); topic_law_states one
-- state's readings, each with words quoted from its code. Filled by a reader's own model, then read by
-- everyone. Statutes only: no reader, no key, no prompt.
create table app.topic_laws (
  id uuid primary key default uuid_v7(),
  topic_key text not null constraint topic_laws_topic_key_check
    check (char_length(topic_key) >= 1 and char_length(topic_key) <= 200),
  label text not null constraint topic_laws_label_check check (char_length(label) >= 1 and char_length(label) <= 200),
  prompt_version text not null,
  plan jsonb,
  status text not null constraint topic_laws_status_check check (status in ('pending', 'done', 'failed')),
  claimed_at timestamptz not null default now(),
  provider text not null constraint topic_laws_provider_check
    check (provider in ('anthropic', 'openai', 'gemini', 'openrouter')),
  model text not null,
  created_at timestamptz not null default now(),
  done_at timestamptz,
  constraint topic_laws_key unique (topic_key, prompt_version),
  constraint topic_laws_done_check check (status <> 'done' or (plan is not null and done_at is not null))
);
create table app.topic_law_states (
  topic_law_id uuid not null constraint topic_law_states_topic_law_id_fkey references app.topic_laws on delete cascade,
  abbr text not null constraint topic_law_states_abbr_check check (abbr ~ '^[a-z]{2}$'),
  status text not null constraint topic_law_states_status_check check (status in ('pending', 'done', 'failed')),
  claimed_at timestamptz not null default now(),
  readings jsonb not null default '[]'::jsonb,   -- [{policy, answer, value, cite, quote, note}]
  sections integer not null default 0,           -- sections of the code the model was sent
  law_as_of timestamptz,                         -- when Kestrel read that state's code
  provider text not null constraint topic_law_states_provider_check
    check (provider in ('anthropic', 'openai', 'gemini', 'openrouter')),
  model text not null,
  done_at timestamptz,
  gaps jsonb,                                    -- why a question has no reading (K-1185): {policy: {why: nothing | none | unsettled, cite, quote, said}}
  constraint topic_law_states_pkey primary key (topic_law_id, abbr),
  constraint topic_law_states_done_check check (status <> 'done' or done_at is not null)
);
-- One comparison a user began (K-1193, decision 0969): what the weekly limit by plan counts. Going on
-- with it is not a new one, and its calls are capped.
create table app.topic_law_runs (
  id uuid primary key default uuid_v7(),
  user_id uuid not null constraint topic_law_runs_user_id_fkey references app.users on delete cascade,
  topic_key text not null constraint topic_law_runs_topic_key_check
    check (char_length(topic_key) >= 1 and char_length(topic_key) <= 200),
  prompt_version text not null,
  calls integer not null default 0 constraint topic_law_runs_calls_check check (calls >= 0),
  started_at timestamptz not null default now()
);
create index topic_law_runs_user on app.topic_law_runs (user_id, started_at);

-- Saved assistant chats (K-743, decision 0728). One thread per conversation, private to its user.
-- workspace_id and client_id name the workspace data the thread used (null when it used none and
-- for a guest's client respectively); leaving that workspace or client hides the thread. Messages
-- hold only the question and the final answer: no tool result, handle, code, or model key.
create table app.ai_threads (
  id uuid primary key default uuid_v7(),
  user_id uuid not null constraint ai_threads_user_id_fkey references app.users on delete cascade,
  title text not null constraint ai_threads_title_check check (char_length(title) >= 1 and char_length(title) <= 120),
  workspace_id uuid constraint ai_threads_workspace_id_fkey references app.workspaces on delete cascade,
  client_id uuid constraint ai_threads_client_id_fkey references app.clients on delete cascade,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  message_count integer not null default 0 constraint ai_threads_message_count_check check (message_count >= 0),
  pinned boolean not null default false,
  constraint ai_threads_client_check check (client_id is null or workspace_id is not null)
);
-- Keyset paging: newest first, ties by id, after (updated_at, id). Both columns descend so the
-- index also serves the oldest-thread prune with a backward scan (K-741).
create index ai_threads_user_updated_id on app.ai_threads (user_id, updated_at desc, id desc);
-- Pinned chats first, then newest, ties by id (K-798). The same index serves the oldest-thread
-- prune backward; the prune skips pinned threads until every thread is pinned. Trigram indexes on
-- the title and body serve the ilike search.
create index ai_threads_user_pinned_updated_id on app.ai_threads (user_id, pinned desc, updated_at desc, id desc);
create index ai_threads_title_trgm on app.ai_threads using gin (title gin_trgm_ops);
create table app.ai_messages (
  id uuid primary key default uuid_v7(),
  thread_id uuid not null constraint ai_messages_thread_id_fkey references app.ai_threads on delete cascade,
  user_id uuid not null constraint ai_messages_user_id_fkey references app.users on delete cascade,
  role text not null constraint ai_messages_role_check check (role in ('user', 'assistant')),
  body text not null constraint ai_messages_body_check check (char_length(body) <= 65536),
  sources jsonb not null default '[]'::jsonb,    -- the links cited
  steps jsonb not null default '[]'::jsonb,      -- one line per step
  checks jsonb,
  provider text not null constraint ai_messages_provider_check
    check (provider in ('anthropic', 'openai', 'gemini', 'openrouter', 'on_device')),
  model text not null,
  mode text not null constraint ai_messages_mode_check check (mode in ('byok', 'on_device')),
  created_at timestamptz not null default now()
);
create index ai_messages_thread_created on app.ai_messages (thread_id, created_at, id);
create index ai_messages_body_trgm on app.ai_messages using gin (body gin_trgm_ops);

-- Share attribution and daily aggregation metrics (K-1238, decision 1005). Privacy-preserving
-- counts of outbound shares and inbound share-link visits; holds no user id, IP, or session data.
create table app.share_metrics (
  day date not null,
  content_type text not null constraint share_metrics_content_type_check
    check (content_type in ('bill', 'bill_text', 'vote', 'person', 'committee', 'executive_order', 'law', 'rule', 'agency', 'rule_filing', 'lobbying_org', 'lobbyist', 'dashboard', 'district_map', 'figure', 'topics')),
  content_id text not null constraint share_metrics_content_id_check
    check (char_length(content_id) >= 1 and char_length(content_id) <= 200),
  channel text not null constraint share_metrics_channel_check
    check (channel in ('copy_link', 'device', 'x', 'bluesky', 'linkedin', 'facebook', 'reddit', 'email')),
  event_kind text not null constraint share_metrics_event_kind_check
    check (event_kind in ('share', 'visit')),
  count integer not null default 1 constraint share_metrics_count_check check (count >= 1),
  updated_at timestamptz not null default now(),
  constraint share_metrics_pkey primary key (day, content_type, content_id, channel, event_kind)
);
create index share_metrics_content_day on app.share_metrics (content_type, content_id, day);

------------------------------------------------------------------------------
-- 15. Row-level security (section 6)
------------------------------------------------------------------------------

-- The web app sets app.user_id with set_config(..., true) inside each transaction.
create or replace function app.current_user_id() returns uuid
language sql stable as $$
  select nullif(current_setting('app.user_id', true), '')::uuid
$$;

create or replace function app.role_in(ws uuid) returns text
language sql stable security definer set search_path = app, pg_temp as $$
  select role from app.memberships where workspace_id = ws and user_id = app.current_user_id()
$$;

create or replace function app.guest_client(ws uuid) returns uuid
language sql stable security definer set search_path = app, pg_temp as $$
  select client_id from app.memberships
  where workspace_id = ws and user_id = app.current_user_id() and role = 'guest'
$$;

-- The signed-in user's workspaces as arrays, for policies on large tables (K-975, decision 0872):
-- `workspace_id = any ((select app.member_workspaces())::uuid[])` runs the function once per query,
-- where app.role_in(workspace_id) runs once per row.
-- They are plpgsql so that a pooled connection keeps their plan.
create or replace function app.member_workspaces() returns uuid[]
language plpgsql stable security definer set search_path = app, pg_temp as $$
begin
  return array(select workspace_id from app.memberships
                where user_id = app.current_user_id() and role <> 'guest');
end $$;

create or replace function app.guest_workspaces() returns uuid[]
language plpgsql stable security definer set search_path = app, pg_temp as $$
begin
  return array(select workspace_id from app.memberships
                where user_id = app.current_user_id() and role = 'guest');
end $$;

create or replace function app.guest_clients() returns uuid[]
language plpgsql stable security definer set search_path = app, pg_temp as $$
begin
  return array(select client_id from app.memberships
                where user_id = app.current_user_id() and role = 'guest');
end $$;

create or replace function app.can_read(ws uuid, row_client uuid) returns boolean
language sql stable as $$
  select case
    when app.role_in(ws) is null then false
    when app.role_in(ws) = 'guest' then row_client is not null and row_client = app.guest_client(ws)
    else true end
$$;

create or replace function app.can_edit(ws uuid) returns boolean
language sql stable as $$ select app.role_in(ws) in ('owner', 'admin', 'editor') $$;

create or replace function app.can_manage(ws uuid) returns boolean
language sql stable as $$ select app.role_in(ws) in ('owner', 'admin') $$;

-- Invitation acceptance runs as the table owner, because the invitee is not a member yet.
create or replace function app.accept_invitation(p_token bytea) returns uuid
language plpgsql security definer set search_path = app, public, pg_temp as $$
declare inv app.invitations; me uuid := app.current_user_id();
begin
  if me is null then raise exception 'not signed in'; end if;
  select * into inv from app.invitations
  where token_hash = sha256(p_token) and accepted_at is null and expires_at > now()
  for update;
  if not found then raise exception 'invitation not valid'; end if;
  if not exists (select 1 from app.users u where u.id = me and u.email = inv.email and u.deleted_at is null) then
    raise exception 'invitation is for another email address';
  end if;
  insert into app.memberships (user_id, workspace_id, role, client_id, invited_by)
  values (me, inv.workspace_id, inv.role, inv.client_id, inv.invited_by)
  on conflict (user_id, workspace_id) do nothing;
  update app.invitations set accepted_at = now(), accepted_by = me where id = inv.id;
  return inv.workspace_id;
end $$;


-- Sign-in: the web role cannot read an app.users row by auth_user_id, because users_read shows
-- only yourself once app.user_id is set. The web app calls this with the Click account id that
-- Supabase Auth verified (docs/decisions/0028-click-sign-in.md). With an email, it creates the user
-- or updates their email and name. With a null email, it only looks the user up, and returns null
-- for a user it has not seen.
create or replace function app.sign_in(p_auth_user_id text, p_email citext, p_name text) returns uuid
language plpgsql security definer set search_path = app, public, pg_temp as $$
declare u app.users;
begin
  if coalesce(p_auth_user_id, '') = '' or p_email = '' then
    raise exception 'an account id is required, and an email may not be empty';
  end if;
  select * into u from app.users where auth_user_id = p_auth_user_id for update;
  if not found then
    if p_email is null then return null; end if;
    -- A new reader's requests can come at once (K-1218): one makes the account, the others wait and find it.
    perform pg_advisory_xact_lock(hashtextextended('app.sign_in:' || p_auth_user_id, 0));
    select * into u from app.users where auth_user_id = p_auth_user_id for update;
    if not found then
      insert into app.users (auth_user_id, email, name) values (p_auth_user_id, p_email, p_name)
      returning id into u.id;
      return u.id;
    end if;
  end if;
  if u.deleted_at is not null then raise exception 'account deleted'; end if;
  if p_email is not null and (u.email is distinct from p_email or u.name is distinct from p_name) then
    update app.users set email = p_email, name = p_name where id = u.id;
  end if;
  return u.id;
end $$;

-- Read-only sign-in lookup (K-191): the app.users id for a Click account id, or null for an
-- account not seen before or a deleted user. A signed-in page view for a known user calls only
-- this, so it makes no write transaction and takes no row lock. The web app falls back to
-- app.sign_in to create the user, update their email and name, or report a deleted account.
create or replace function app.user_for(p_auth_user_id text) returns uuid
language sql stable security definer set search_path = app, public, pg_temp as $$
  select id from app.users where auth_user_id = p_auth_user_id and deleted_at is null
$$;

-- Whether an amendment draft is built on a bill version (K-184, decision 0280): a draft based on
-- it, or a saved draft revision of one of its sections (`p_sections`, the version's section ids;
-- a rebased draft's revisions can stay on the old version). The normalizer cannot read app
-- tables, so the text path asks this before it rewrites a version's sections and line map: a
-- version a draft uses keeps both, so a saved edit never lands on another provision.
create or replace function app.version_has_drafts(p_version uuid, p_sections uuid[]) returns boolean
language sql stable security definer set search_path = app, public, pg_temp as $$
  select exists (select 1 from app.amendment_drafts where bill_version_id = p_version)
      or exists (select 1 from app.draft_revisions where section_id = any(p_sections))
$$;

-- The app rows on one copy of a carried-over bill (K-328, decision 0401), with the member each
-- move runs as. The one-off script apps/web/scripts/move-carryover-app-rows.ts moves them under
-- the usual policies before the carryover merge (decision 0389) runs again. It reads each
-- workspace's rows as each of its members in turn, and refuses two bills that are not copies of
-- one bill (same legislature, type and number, in a term and its year or two years of one term).
create or replace function app.carryover_app_rows(p_kept uuid, p_other uuid)
returns table (tbl text, row_id uuid, workspace_id uuid, actor uuid)
language plpgsql security definer set search_path = app, public, pg_temp as $$
declare caller text := current_setting('app.user_id', true); m record;
begin
  if not exists (
    select 1 from core.bills k join core.sessions ks on ks.id = k.session_id
      join core.bills o on o.id = p_other join core.sessions os on os.id = o.session_id
     where k.id = p_kept and k.id <> o.id and k.jurisdiction_id = o.jurisdiction_id
       and k.bill_type = o.bill_type and k.base_number = o.base_number
       and (ks.id = os.parent_id or os.id = ks.parent_id or ks.parent_id = os.parent_id)) then
    raise exception 'not two copies of one carried-over bill: % and %', p_kept, p_other;
  end if;
  create temp table if not exists pg_temp.carryover_rows (tbl text, row_id uuid, workspace_id uuid, actor uuid) on commit drop;
  truncate pg_temp.carryover_rows;
  for m in select ms.user_id, ms.workspace_id from app.memberships ms order by ms.workspace_id, ms.user_id loop
    perform set_config('app.user_id', m.user_id::text, true);
    insert into pg_temp.carryover_rows
      select 'watchlist_items', x.id, x.workspace_id, null::uuid from app.watchlist_items x
       where x.workspace_id = m.workspace_id and x.bill_id = p_other
      union all
      select 'positions', x.id, x.workspace_id, null::uuid from app.positions x
       where x.workspace_id = m.workspace_id and x.bill_id = p_other
      union all
      select 'lobby_activity', x.id, x.workspace_id, null::uuid from app.lobby_activity x
       where x.workspace_id = m.workspace_id and x.bill_id = p_other
      union all
      select 'notes', x.id, x.workspace_id, x.author_id from app.notes x
       where x.workspace_id = m.workspace_id and x.bill_id = p_other
      union all
      select 'text_annotations', x.id, x.workspace_id, x.author_id from app.text_annotations x
       where x.workspace_id = m.workspace_id and x.bill_id = p_other
      union all
      select 'bill_views', x.id, x.workspace_id, x.user_id from app.bill_views x
       where x.workspace_id = m.workspace_id and x.bill_id = p_other
      union all
      select 'amendment_drafts', x.id, x.workspace_id, null::uuid from app.amendment_drafts x
       where x.workspace_id = m.workspace_id
         and x.bill_version_id in (select v.id from core.bill_versions v where v.bill_id = p_other);
  end loop;
  perform set_config('app.user_id', coalesce(caller, ''), true);
  return query
    select distinct on (r.tbl, r.row_id) r.tbl, r.row_id, r.workspace_id,
           case
             when r.tbl = 'bill_views' then
               (select ms.user_id from app.memberships ms where ms.workspace_id = r.workspace_id and ms.user_id = r.actor)
             when r.tbl in ('notes', 'text_annotations') then
               (select ms.user_id from app.memberships ms where ms.workspace_id = r.workspace_id and ms.user_id = r.actor
                   and ms.role in ('owner', 'admin', 'editor'))
             else
               (select ms.user_id from app.memberships ms where ms.workspace_id = r.workspace_id
                   and ms.role in ('owner', 'admin', 'editor')
                 order by array_position(array['owner', 'admin', 'editor'], ms.role), ms.user_id limit 1)
           end
      from pg_temp.carryover_rows r
     order by r.tbl, r.row_id;
end $$;

-- Workspace creation: ws_read hides a new workspace until a membership exists, so a policy cannot
-- check that the creator made it. This writes the workspace and the owner membership together.
create or replace function app.create_workspace(p_slug citext, p_name text) returns uuid
language plpgsql security definer set search_path = app, public, pg_temp as $$
declare me uuid := app.current_user_id(); ws uuid := uuid_v7();
begin
  if me is null then raise exception 'not signed in'; end if;
  insert into app.workspaces (id, slug, name, created_by) values (ws, p_slug, p_name, me);
  insert into app.memberships (user_id, workspace_id, role) values (me, ws, 'owner');
  return ws;
end $$;

-- Invitation page: the invitee is not a member yet, so the web role cannot read the workspace.
-- Returns one row for an open, unexpired invitation whose token matches, and nothing otherwise.
-- workspaces, clients, and watchlist_items force row-level security on their owner, so the
-- reads run as the inviter for the rest of this call, then the caller's id is put back.
create or replace function app.invitation_preview(p_token bytea)
returns table (
  workspace_name text, plan text, inviter_name text, inviter_email citext, role text,
  client_name text, note text, email citext, invited_at timestamptz, expires_at timestamptz,
  bill_count bigint)
language plpgsql security definer set search_path = app, public, pg_temp as $$
declare inv app.invitations; caller text := current_setting('app.user_id', true);
begin
  select * into inv from app.invitations i
  where i.token_hash = sha256(p_token) and i.accepted_at is null and i.expires_at > now();
  if not found then return; end if;
  perform set_config('app.user_id', inv.invited_by::text, true);
  return query
    select w.name, w.plan, u.name, u.email, inv.role, c.name, inv.note, inv.email, inv.created_at,
           inv.expires_at,
           (select count(distinct wi.bill_id) from app.watchlist_items wi
            where wi.workspace_id = inv.workspace_id
              and (inv.client_id is null or wi.client_id = inv.client_id))
    from app.workspaces w
    join app.users u on u.id = inv.invited_by
    left join app.clients c on c.id = inv.client_id
    where w.id = inv.workspace_id and w.deleted_at is null;
  perform set_config('app.user_id', coalesce(caller, ''), true);
end $$;

-- Invitations waiting for the signed-in user, for the workspace menu (design spec section 7).
-- The invitee cannot read app.invitations (invitations_manage) or the workspace (ws_read), and
-- only the token's hash is stored, so the menu cannot link to /invite/[token]. This lists the
-- open, unexpired invitations sent to the caller's own address. workspaces and clients force
-- row-level security on their owner, so each read runs as that invitation's inviter, then the
-- caller's id is put back.
create or replace function app.my_invitations()
returns table (
  id uuid, workspace_name text, role text, client_name text, inviter_name text,
  invited_at timestamptz, expires_at timestamptz)
language plpgsql security definer set search_path = app, public, pg_temp as $$
declare me uuid := app.current_user_id(); inv app.invitations;
begin
  if me is null then return; end if;
  for inv in
    select i.* from app.invitations i join app.users u on u.email = i.email
    where u.id = me and u.deleted_at is null and i.accepted_at is null and i.expires_at > now()
    order by i.created_at desc
  loop
    perform set_config('app.user_id', inv.invited_by::text, true);
    return query
      select inv.id, w.name, inv.role, c.name, iu.name, inv.created_at, inv.expires_at
      from app.workspaces w
      join app.users iu on iu.id = inv.invited_by
      left join app.clients c on c.id = inv.client_id
      where w.id = inv.workspace_id and w.deleted_at is null;
  end loop;
  perform set_config('app.user_id', me::text, true);
end $$;

-- Accepting from the workspace menu. The same rules as app.accept_invitation(token): open,
-- unexpired, and sent to the caller's own address, which Click's sign-in has verified.
create or replace function app.accept_invitation_by_id(p_id uuid) returns uuid
language plpgsql security definer set search_path = app, public, pg_temp as $$
declare inv app.invitations; me uuid := app.current_user_id();
begin
  if me is null then raise exception 'not signed in'; end if;
  select * into inv from app.invitations
  where id = p_id and accepted_at is null and expires_at > now()
  for update;
  if not found then raise exception 'invitation not valid'; end if;
  if not exists (select 1 from app.users u where u.id = me and u.email = inv.email and u.deleted_at is null) then
    raise exception 'invitation is for another email address';
  end if;
  insert into app.memberships (user_id, workspace_id, role, client_id, invited_by)
  values (me, inv.workspace_id, inv.role, inv.client_id, inv.invited_by)
  on conflict (user_id, workspace_id) do nothing;
  update app.invitations set accepted_at = now(), accepted_by = me where id = inv.id;
  return inv.workspace_id;
end $$;

-- Domain joining (F-35, docs/decisions/0129-domain-joining.md). An owner or admin turns it on for
-- the domain of their own verified email, which writes one app.workspace_domains row. A signed-in
-- user whose verified email is at that domain may then join as a viewer without an invitation.
-- The web app passes the email only after Click's Auth server (getUser) reports it confirmed, and
-- each function checks it is the caller's own app.users email, so a browser cannot name a domain.
-- workspaces and workspace_domains force row-level security on their owner, so the reads run as
-- an owner or admin of that workspace whose own email is at the domain, then the caller's id is
-- put back. A workspace whose managers have all left the domain is no longer open to it.

-- The workspaces the caller may join by domain, for the workspace picker.
create or replace function app.domain_workspaces(p_verified_email citext)
returns table (id uuid, name text, slug citext)
language plpgsql security definer set search_path = app, public, pg_temp as $$
declare me uuid := app.current_user_id(); dom text; cand record;
begin
  if me is null or p_verified_email is null then return; end if;
  if not exists (select 1 from app.users u where u.id = me and u.email = p_verified_email and u.deleted_at is null) then
    return;
  end if;
  dom := lower(split_part(p_verified_email::text, '@', 2));
  if dom = '' then return; end if;
  for cand in
    select distinct on (m.workspace_id) m.workspace_id as ws, m.user_id as host
    from app.memberships m join app.users u on u.id = m.user_id
    where m.role in ('owner', 'admin') and u.deleted_at is null
      and lower(split_part(u.email::text, '@', 2)) = dom
      and not exists (select 1 from app.memberships mine where mine.workspace_id = m.workspace_id and mine.user_id = me)
    order by m.workspace_id, m.joined_at
  loop
    perform set_config('app.user_id', cand.host::text, true);
    return query
      select w.id, w.name, w.slug from app.workspaces w
      where w.id = cand.ws and w.deleted_at is null and w.plan in ('team', 'firm')
        and exists (select 1 from app.workspace_domains d
                    where d.workspace_id = w.id and lower(d.domain::text) = dom and d.verified_at is not null);
  end loop;
  perform set_config('app.user_id', me::text, true);
end $$;

-- Joining by domain: the same checks, then the plan's seats (Team 10; Firm 50, or more when the
-- subscription holds more), counting open invitations,
-- under the lock the invite action takes (apps/web/lib/data/limits.ts). Inserts only a viewer
-- membership, and one audit row as the new member.
create or replace function app.join_by_domain(p_workspace uuid, p_verified_email citext) returns citext
language plpgsql security definer set search_path = app, public, pg_temp as $$
declare me uuid := app.current_user_id(); dom text; host uuid; w app.workspaces; used int; seats int;
begin
  if me is null then raise exception 'not signed in'; end if;
  if p_verified_email is null
     or not exists (select 1 from app.users u where u.id = me and u.email = p_verified_email and u.deleted_at is null) then
    raise exception 'email not verified';
  end if;
  dom := lower(split_part(p_verified_email::text, '@', 2));
  if exists (select 1 from app.memberships m where m.workspace_id = p_workspace and m.user_id = me) then
    raise exception 'already a member';
  end if;
  select m.user_id into host
  from app.memberships m join app.users u on u.id = m.user_id
  where m.workspace_id = p_workspace and m.role in ('owner', 'admin') and u.deleted_at is null
    and lower(split_part(u.email::text, '@', 2)) = dom
  order by m.joined_at limit 1;
  if host is null or dom = '' then raise exception 'workspace not open to this domain'; end if;
  perform pg_advisory_xact_lock(hashtext('kestrel.invite:' || p_workspace::text));
  perform set_config('app.user_id', host::text, true);
  select * into w from app.workspaces ws
  where ws.id = p_workspace and ws.deleted_at is null and ws.plan in ('team', 'firm');
  if not found or not exists (select 1 from app.workspace_domains d
                              where d.workspace_id = p_workspace and lower(d.domain::text) = dom
                                and d.verified_at is not null) then
    raise exception 'workspace not open to this domain';
  end if;
  select (select count(*) from app.memberships m where m.workspace_id = p_workspace)
       + (select count(*) from app.invitations i
          where i.workspace_id = p_workspace and i.accepted_at is null and i.expires_at > now())
    into used;
  select case w.plan when 'team' then 10
         else greatest(50, coalesce((select b.seats from app.billing b where b.workspace_id = p_workspace), 0)) end
    into seats;
  if used >= seats then raise exception 'workspace is full'; end if;
  perform set_config('app.user_id', me::text, true);
  insert into app.memberships (user_id, workspace_id, role) values (me, p_workspace, 'viewer');
  insert into app.audit_log (workspace_id, actor_id, action, target_type, target_id, after)
  values (p_workspace, me, 'member.joined_by_domain', 'user', me::text,
          jsonb_build_object('role', 'viewer', 'domain', dom));
  return w.slug;
end $$;

-- The bot's sender lookup (K-78): the verified identities of one address or Slack user, with
-- the workspace and role, for current members of live workspaces only. The bot calls it before
-- it knows the user, so it runs as the owner; workspaces force row-level security on their
-- owner, so each workspace is read as the matched member, then the caller's id is put back.
create or replace function app.bot_senders(p_provider text, p_external_id text)
returns table (identity_id uuid, user_id uuid, workspace_id uuid, slug citext, name text, plan text, role text)
language plpgsql security definer set search_path = app, public, pg_temp as $$
declare caller text := current_setting('app.user_id', true); cand record;
begin
  for cand in
    select ci.id, ci.user_id, ci.workspace_id, m.role from app.channel_identities ci
    join app.memberships m on m.user_id = ci.user_id and m.workspace_id = ci.workspace_id
    join app.users u on u.id = ci.user_id and u.deleted_at is null
    where ci.provider = p_provider and ci.verified_at is not null
      and ci.external_id = case when p_provider = 'email' then lower(p_external_id) else p_external_id end
    order by ci.workspace_id
  loop
    perform set_config('app.user_id', cand.user_id::text, true);
    return query
      select cand.id, cand.user_id, w.id, w.slug, w.name, w.plan, cand.role
      from app.workspaces w where w.id = cand.workspace_id and w.deleted_at is null;
  end loop;
  perform set_config('app.user_id', coalesce(caller, ''), true);
end $$;

do $$
declare t text;
begin
  foreach t in array array[
    'users', 'workspaces', 'clients', 'memberships', 'invitations', 'workspace_domains',
    'watchlists', 'watchlist_items', 'positions', 'notes', 'amendment_drafts', 'draft_revisions', 'draft_comments',
    'slack_connections', 'alert_rules', 'deliveries', 'delivery_rules', 'reports', 'report_runs', 'billing', 'audit_log', 'ws_pipeline',
    'ws_panels', 'follows', 'seen_marks', 'bill_views', 'lobby_activity', 'channel_identities', 'bot_messages',
    'text_annotations', 'ws_district_figures', 'ws_pipeline_daily', 'lobby_filings', 'saved_views', 'calendar_feeds',
    'rule_follows', 'watchlist_rules', 'rule_deliveries']
  loop
    execute format('alter table app.%I enable row level security', t);
    -- FORCE makes the owner obey the policies too. The helper functions run as the owner and read
    -- memberships, invitations, and users, so those three stay unforced to avoid infinite recursion.
    -- app.bot_senders() reads channel_identities as the owner before any user is known (K-78).
    -- app.version_has_drafts() reads amendment_drafts and draft_revisions as the owner for the
    -- normalizer, which has no user, and returns only whether a draft uses a version (decision 0280).
    -- No application role owns any table, so the policies still bind every login role.
    if t not in ('memberships', 'invitations', 'users', 'channel_identities', 'amendment_drafts',
                 'draft_revisions', 'calendar_feeds') then
      execute format('alter table app.%I force row level security', t);
    end if;
  end loop;
end $$;

-- users: yourself, and people who share a workspace with you
create policy users_read on app.users for select using (
  id = app.current_user_id() or exists (
    select 1 from app.memberships m join app.memberships me on me.workspace_id = m.workspace_id
    where m.user_id = app.users.id and me.user_id = app.current_user_id()));
create policy users_self on app.users for update using (id = app.current_user_id());
create policy users_insert_self on app.users for insert with check (id = app.current_user_id());

create policy ws_read on app.workspaces for select using (app.role_in(id) is not null);
create policy ws_update on app.workspaces for update using (app.can_manage(id));
create policy ws_insert on app.workspaces for insert with check (created_by = app.current_user_id());

create policy clients_read on app.clients for select using (app.can_read(workspace_id, id));
create policy clients_write on app.clients for all using (app.can_manage(workspace_id)) with check (app.can_manage(workspace_id));

create policy memberships_read on app.memberships for select using (
  user_id = app.current_user_id() or (app.role_in(workspace_id) is not null and app.role_in(workspace_id) <> 'guest'));
create policy memberships_write on app.memberships for all using (app.can_manage(workspace_id)) with check (app.can_manage(workspace_id));
-- A workspace's first owner membership comes from app.create_workspace().

create policy invitations_manage on app.invitations for all using (app.can_manage(workspace_id)) with check (app.can_manage(workspace_id));
create policy domains_manage on app.workspace_domains for all using (app.can_manage(workspace_id)) with check (app.can_manage(workspace_id));

create policy watchlists_read on app.watchlists for select using (app.can_read(workspace_id, client_id));
create policy watchlists_write on app.watchlists for all using (app.can_edit(workspace_id)) with check (app.can_edit(workspace_id));

create policy items_read on app.watchlist_items for select using (app.can_read(workspace_id, client_id));
create policy items_write on app.watchlist_items for all using (app.can_edit(workspace_id)) with check (app.can_edit(workspace_id));

-- A client guest reads only positions held for their own client (decision 0143).
create policy positions_read on app.positions for select using (app.can_read(workspace_id, client_id));
create policy positions_write on app.positions for all using (app.can_edit(workspace_id)) with check (app.can_edit(workspace_id));

create policy notes_read on app.notes for select using (
  app.role_in(workspace_id) in ('owner', 'admin', 'editor', 'viewer')
  and (visibility = 'workspace' or author_id = app.current_user_id()));
create policy notes_write on app.notes for all using (app.can_edit(workspace_id) and author_id = app.current_user_id())
  with check (app.can_edit(workspace_id) and author_id = app.current_user_id());

create policy drafts_read on app.amendment_drafts for select using (
  case
    when app.role_in(workspace_id) is null then false
    when app.role_in(workspace_id) = 'guest' then status = 'client' and client_id = app.guest_client(workspace_id)
    else true end);
create policy drafts_write on app.amendment_drafts for all using (app.can_edit(workspace_id)) with check (app.can_edit(workspace_id));

create policy revisions_read on app.draft_revisions for select using (app.role_in(workspace_id) in ('owner', 'admin', 'editor', 'viewer'));
create policy revisions_insert on app.draft_revisions for insert with check (app.can_edit(workspace_id) and author_id = app.current_user_id());

create policy comments_read on app.draft_comments for select using (app.role_in(workspace_id) in ('owner', 'admin', 'editor', 'viewer'));
create policy comments_insert on app.draft_comments for insert with check (app.can_edit(workspace_id) and author_id = app.current_user_id());

create policy slack_manage on app.slack_connections for all using (app.can_manage(workspace_id)) with check (app.can_manage(workspace_id));

create policy rules_own on app.alert_rules for all
  using (user_id = app.current_user_id() and app.role_in(workspace_id) is not null)
  with check (user_id = app.current_user_id() and app.role_in(workspace_id) is not null);

-- Own bill alerts, in a workspace the user still belongs to; a client guest only those whose bill is
-- on their own client's open lists (K-975, decision 0872). Marking read repeats the whole test,
-- because an UPDATE that reads no column is held to the update policy alone.
-- CASE keeps the arrays out of index conditions: as `any (...) or (...)` the planner read the user's
-- whole history through a bitmap instead of the newest page.
-- `is not null` tells the planner that nearly every row passes; as a bare boolean it guessed half,
-- and could still pick the bitmap.
-- `offset 0` keeps the guest's test a lookup per row, not one read of the client's whole list.
create policy deliveries_own on app.deliveries for select using (
  user_id = (select app.current_user_id()) and (case
    when workspace_id = any ((select app.member_workspaces())::uuid[]) then 1
    when workspace_id = any ((select app.guest_workspaces())::uuid[]) and exists (
      select 1 from app.watchlist_items i join app.watchlists w on w.id = i.watchlist_id
       where i.workspace_id = deliveries.workspace_id
         and i.bill_id = (select k.bill_id from core.event_keys k where k.id = deliveries.event_id)
         and i.client_id = any ((select app.guest_clients())::uuid[]) and w.archived_at is null
      offset 0) then 1 end) is not null);
create policy deliveries_mark_read on app.deliveries for update using (
  user_id = (select app.current_user_id()) and (case
    when workspace_id = any ((select app.member_workspaces())::uuid[]) then 1
    when workspace_id = any ((select app.guest_workspaces())::uuid[]) and exists (
      select 1 from app.watchlist_items i join app.watchlists w on w.id = i.watchlist_id
       where i.workspace_id = deliveries.workspace_id
         and i.bill_id = (select k.bill_id from core.event_keys k where k.id = deliveries.event_id)
         and i.client_id = any ((select app.guest_clients())::uuid[]) and w.archived_at is null
      offset 0) then 1 end) is not null);
create policy delivery_rules_own on app.delivery_rules for select using (
  user_id = (select app.current_user_id()) and (case
    when workspace_id = any ((select app.member_workspaces())::uuid[]) then 1
    when workspace_id = any ((select app.guest_workspaces())::uuid[]) then 1 end) is not null);

create policy reports_read on app.reports for select using (
  case
    when app.role_in(workspace_id) is null then false
    when app.role_in(workspace_id) = 'guest' then shared_with_client and client_id = app.guest_client(workspace_id)
    else true end);
create policy reports_write on app.reports for all using (app.can_edit(workspace_id)) with check (app.can_edit(workspace_id));

create policy report_runs_read on app.report_runs for select using (
  exists (select 1 from app.reports r where r.id = report_id));   -- inherits app.reports policies
-- A run belongs to a report of the same workspace and names its own requester (K-16).
create policy report_runs_insert on app.report_runs for insert with check (
  app.can_edit(workspace_id) and requested_by = app.current_user_id()
  and exists (select 1 from app.reports r where r.id = report_id and r.workspace_id = report_runs.workspace_id));

create policy billing_read on app.billing for select using (app.can_manage(workspace_id));

create policy pipeline_read on app.ws_pipeline for select using (app.can_read(workspace_id, client_id));
create policy ws_panels_read on app.ws_panels for select using (app.can_read(workspace_id, client_id));
create policy ws_district_figures_read on app.ws_district_figures for select using (app.can_read(workspace_id, client_id));
create policy ws_pipeline_daily_read on app.ws_pipeline_daily for select using (app.can_read(workspace_id, client_id));

create policy audit_read on app.audit_log for select using (app.can_manage(workspace_id));
create policy audit_insert on app.audit_log for insert with check (
  app.role_in(workspace_id) is not null and actor_id = app.current_user_id());
-- An editor reads only the rows their own removal, bulk change, and undo wrote, for 15 minutes
-- (K-929, K-940). Ordinary individual edits share the bulk action names but carry no undo token,
-- so they stay hidden from the editor's direct SQL; bulk.undone is a marker read on its own.
create policy audit_undo_read on app.audit_log for select using (
  actor_id = app.current_user_id()
  and (
    action in ('item.removed', 'position.removed', 'removal.undone')
    or (action in ('item.assigned', 'position.changed', 'item.added')
        and after ->> 'undo' ~* '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$')
    or action = 'bulk.undone'
  )
  and at > now() - interval '15 minutes'
  and app.can_edit(workspace_id));

-- Row-level security for the two new tables (AGENTS.md rule 15). Client guests see neither.
-- saved_views: a view is its maker's until shared; a shared view is read by every member who is
-- not a client guest. Only an editor or above may share. The maker, or an owner or admin, renames
-- and deletes. calendar_feeds: a member reads and writes only their own feed.
CREATE POLICY saved_views_read ON app.saved_views FOR SELECT
  USING (app.role_in(workspace_id) in ('owner', 'admin', 'editor', 'viewer')
         and (shared or created_by = app.current_user_id()));
CREATE POLICY saved_views_insert ON app.saved_views FOR INSERT
  WITH CHECK (app.role_in(workspace_id) in ('owner', 'admin', 'editor', 'viewer')
              and created_by = app.current_user_id()
              and (not shared or app.can_edit(workspace_id))
              and (list_id is null or exists (select 1 from app.watchlists w
                                               where w.id = saved_views.list_id and w.workspace_id = saved_views.workspace_id)));
CREATE POLICY saved_views_update ON app.saved_views FOR UPDATE
  USING (app.role_in(workspace_id) in ('owner', 'admin', 'editor', 'viewer')
         and (created_by = app.current_user_id() or app.can_manage(workspace_id)))
  WITH CHECK (app.role_in(workspace_id) in ('owner', 'admin', 'editor', 'viewer')
              and (not shared or app.can_edit(workspace_id))
              and (list_id is null or exists (select 1 from app.watchlists w
                                               where w.id = saved_views.list_id and w.workspace_id = saved_views.workspace_id)));
CREATE POLICY saved_views_delete ON app.saved_views FOR DELETE
  USING (app.role_in(workspace_id) in ('owner', 'admin', 'editor', 'viewer')
         and (created_by = app.current_user_id() or app.can_manage(workspace_id)));
-- Not forced: app.calendar_feed_owner() reads this table as its owner, before any user is known
-- (a calendar app has no session). No login role owns the table, so the policies still bind them.
CREATE POLICY calendar_feeds_own ON app.calendar_feeds FOR ALL
  USING (user_id = app.current_user_id() and app.role_in(workspace_id) in ('owner', 'admin', 'editor', 'viewer'))
  WITH CHECK (user_id = app.current_user_id() and app.role_in(workspace_id) in ('owner', 'admin', 'editor', 'viewer'));

-- The feed route has no session: it holds only the token's hash. This returns who the live feed
-- belongs to, and nothing when the feed is revoked, the member is gone or became a client guest,
-- or the workspace is deleted. The route then reads the hearings as that member, under the same
-- policies as any page, so a removed member's feed answers 404 at once. The feed and membership
-- are read as the function's owner; the workspace, whose row-level security binds its owner too,
-- is read as the matched member (app.bot_senders does the same), then the caller's id is put back.
CREATE OR REPLACE FUNCTION app.calendar_feed_owner(p_hash text) RETURNS TABLE (user_id uuid, workspace_id uuid, slug text)
LANGUAGE plpgsql SECURITY DEFINER SET search_path = app, pg_temp AS $$
declare caller text := current_setting('app.user_id', true); cand record;
begin
  for cand in
    select f.user_id as uid, f.workspace_id as wid
      from app.calendar_feeds f
      join app.memberships m on m.workspace_id = f.workspace_id and m.user_id = f.user_id
                            and m.role in ('owner', 'admin', 'editor', 'viewer')
     where f.token_hash = p_hash and f.revoked_at is null
     order by f.workspace_id
  loop
    perform set_config('app.user_id', cand.uid::text, true);
    return query
      select cand.uid, cand.wid, w.slug::text
        from app.workspaces w
       where w.id = cand.wid and w.deleted_at is null;
  end loop;
  perform set_config('app.user_id', coalesce(caller, ''), true);
end $$;
REVOKE ALL ON FUNCTION app.calendar_feed_owner(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION app.calendar_feed_owner(text) TO kestrel_web;

create policy follows_read on app.follows for select using (app.role_in(workspace_id) in ('owner', 'admin', 'editor', 'viewer'));
create policy follows_write on app.follows for all using (app.can_edit(workspace_id)) with check (app.can_edit(workspace_id));

CREATE POLICY rule_follows_read ON app.rule_follows FOR SELECT USING (app.role_in(workspace_id) in ('owner', 'admin', 'editor', 'viewer'));
CREATE POLICY rule_follows_write ON app.rule_follows FOR ALL USING (app.can_edit(workspace_id)) WITH CHECK (app.can_edit(workspace_id));
CREATE POLICY watchlist_rules_read ON app.watchlist_rules FOR SELECT USING (app.can_read(workspace_id, client_id));
CREATE POLICY watchlist_rules_write ON app.watchlist_rules FOR ALL USING (app.can_edit(workspace_id)) WITH CHECK (app.can_edit(workspace_id));
-- Own rows, in a workspace the user still belongs to; a client guest only those about a
-- rulemaking on their own client's open lists (K-944).
CREATE POLICY rule_deliveries_own ON app.rule_deliveries FOR SELECT USING (
  user_id = app.current_user_id() AND (app.role_in(workspace_id) IN ('owner', 'admin', 'editor', 'viewer')
    OR (app.role_in(workspace_id) = 'guest' AND EXISTS (
      SELECT 1 FROM app.alert_rules r
        JOIN app.watchlist_rules i ON i.workspace_id = r.workspace_id AND i.target = r.scope->>'rule_target'
        JOIN app.watchlists w ON w.id = i.watchlist_id
       WHERE r.id = rule_deliveries.rule_id AND r.scope->>'rule_kind' = 'rulemaking'
         AND i.workspace_id = rule_deliveries.workspace_id AND w.archived_at IS NULL
         AND app.can_read(i.workspace_id, i.client_id)))));
CREATE POLICY rule_deliveries_mark_read ON app.rule_deliveries FOR UPDATE USING (
  user_id = app.current_user_id() AND app.role_in(workspace_id) IS NOT NULL);

-- Each user's own last looks, in a workspace they belong to.
create policy seen_marks_own on app.seen_marks for all
  using (user_id = app.current_user_id() and app.role_in(workspace_id) is not null)
  with check (user_id = app.current_user_id() and app.role_in(workspace_id) is not null);

-- Each user's own bill views; owners, admins, and editors also read the views of members who are
-- not client guests (the Team view, decision 0251). Only the viewer writes or clears a view.
create policy bill_views_read on app.bill_views for select using (
  (user_id = app.current_user_id() and app.role_in(workspace_id) is not null)
  or (app.can_edit(workspace_id) and exists (
    select 1 from app.memberships m
     where m.workspace_id = app.bill_views.workspace_id and m.user_id = app.bill_views.user_id and m.role <> 'guest')));
create policy bill_views_insert on app.bill_views for insert
  with check (user_id = app.current_user_id() and app.role_in(workspace_id) is not null);
create policy bill_views_update on app.bill_views for update
  using (user_id = app.current_user_id() and app.role_in(workspace_id) is not null)
  with check (user_id = app.current_user_id() and app.role_in(workspace_id) is not null);
create policy bill_views_delete on app.bill_views for delete
  using (user_id = app.current_user_id() and app.role_in(workspace_id) is not null);

create policy text_annotations_read on app.text_annotations for select
  using (app.role_in(workspace_id) in ('owner', 'admin', 'editor', 'viewer'));
create policy text_annotations_insert on app.text_annotations for insert
  with check (app.can_edit(workspace_id) and author_id = app.current_user_id());
create policy text_annotations_delete on app.text_annotations for delete
  using (app.can_edit(workspace_id) and (author_id = app.current_user_id() or app.can_manage(workspace_id)));

-- The lobbying log: members other than client guests read it, editors and up write it (K-63).
create policy lobby_activity_read on app.lobby_activity for select using (app.role_in(workspace_id) in ('owner', 'admin', 'editor', 'viewer'));
create policy lobby_activity_write on app.lobby_activity for all using (app.can_edit(workspace_id)) with check (app.can_edit(workspace_id));
-- Owners and admins mark or clear anyone's month; an editor only their own (decision 0320).
create policy lobby_filings_read on app.lobby_filings for select using (app.role_in(workspace_id) in ('owner', 'admin', 'editor', 'viewer'));
create policy lobby_filings_write on app.lobby_filings for all
  using (app.can_manage(workspace_id) or (app.can_edit(workspace_id) and lobbyist_id = app.current_user_id()))
  with check (app.can_manage(workspace_id) or (app.can_edit(workspace_id) and lobbyist_id = app.current_user_id()));

-- Bot identities (K-78): each member reads and links their own; an owner or admin reads and
-- unlinks the workspace's. An email identity must be the member's own account address.
create policy identities_read on app.channel_identities for select using (
  (user_id = app.current_user_id() and app.role_in(workspace_id) is not null) or app.can_manage(workspace_id));
create policy identities_insert on app.channel_identities for insert with check (
  user_id = app.current_user_id() and app.role_in(workspace_id) is not null
  and (provider <> 'email' or external_id = (select lower(u.email::text) from app.users u where u.id = app.current_user_id())));
create policy identities_update on app.channel_identities for update
  using (user_id = app.current_user_id() and app.role_in(workspace_id) is not null)
  with check (user_id = app.current_user_id() and app.role_in(workspace_id) is not null);
create policy identities_delete on app.channel_identities for delete using (
  (user_id = app.current_user_id() and app.role_in(workspace_id) is not null) or app.can_manage(workspace_id));

-- Bot messages (K-78): the bot writes each one as the matched member; a member reads their own,
-- and an owner or admin reads the workspace's.
create policy bot_messages_read on app.bot_messages for select using (
  (user_id = app.current_user_id() and app.role_in(workspace_id) is not null) or app.can_manage(workspace_id));
create policy bot_messages_insert on app.bot_messages for insert with check (
  user_id = app.current_user_id() and app.role_in(workspace_id) is not null);
create policy bot_messages_update on app.bot_messages for update
  using (user_id = app.current_user_id() and app.role_in(workspace_id) is not null)
  with check (user_id = app.current_user_id() and app.role_in(workspace_id) is not null);

-- Bring-your-own-model answers (K-700, decision 0681). ai_outputs is enabled but not forced:
-- app.ai_served() bumps the served count as the owner for a signed-out reader. Anyone reads a done
-- public answer; a signed-in user also sees public claims in flight (no key, no text) so a request
-- can wait for one; an owner reads their private answers. A workspace answer (K-725, decision
-- 0702) is read through app.can_read, which checks app.memberships: members read the
-- workspace-wide rows and every client's, a client guest only their own client's. A key's
-- workspace answer is shared with them; an on-device one stays its owner's while still a member.
alter table app.ai_outputs enable row level security;
alter table app.ai_generations enable row level security;
alter table app.ai_generations force row level security;
create policy ai_outputs_read on app.ai_outputs for select using (
  (visibility = 'public' and (status = 'done' or app.current_user_id() is not null))
  or (visibility = 'private' and owner_user_id = app.current_user_id())
  or (visibility = 'workspace' and app.can_read(workspace_id, client_id)
      and (owner_user_id is null or owner_user_id = app.current_user_id())));
create policy ai_outputs_insert on app.ai_outputs for insert with check (
  app.current_user_id() is not null
  and ((visibility = 'public' and owner_user_id is null)
    or (visibility = 'private' and owner_user_id = app.current_user_id())
    or (visibility = 'workspace' and app.can_read(workspace_id, client_id)
        and (owner_user_id is null or owner_user_id = app.current_user_id()))));
create policy ai_outputs_update on app.ai_outputs for update
  using (app.current_user_id() is not null
    and ((visibility = 'public' and status <> 'done')
      or (visibility = 'private' and owner_user_id = app.current_user_id())
      or (visibility = 'workspace' and app.can_read(workspace_id, client_id)
          and ((owner_user_id is null and status <> 'done') or owner_user_id = app.current_user_id()))))
  with check (app.current_user_id() is not null
    and ((visibility = 'public' and owner_user_id is null)
      or (visibility = 'private' and owner_user_id = app.current_user_id())
      or (visibility = 'workspace' and app.can_read(workspace_id, client_id)
          and (owner_user_id is null or owner_user_id = app.current_user_id()))));
create policy ai_generations_read on app.ai_generations for select using (user_id = app.current_user_id());
create policy ai_generations_insert on app.ai_generations for insert with check (user_id = app.current_user_id());
create policy ai_generations_update on app.ai_generations for update
  using (user_id = app.current_user_id()) with check (user_id = app.current_user_id());

-- The law on any topic, compared (K-1082, decision 0940). Public statutes, read by one signed-in
-- reader's model and kept for everyone. Anyone reads what is done; a signed-in user also sees a claim
-- in flight, so a second reader waits for it. A done row is never changed until it is 90 days old.
alter table app.topic_laws enable row level security;
alter table app.topic_laws force row level security;
alter table app.topic_law_states enable row level security;
alter table app.topic_law_states force row level security;
create policy topic_laws_read on app.topic_laws for select
  using (status = 'done' or app.current_user_id() is not null);
create policy topic_laws_insert on app.topic_laws for insert
  with check (app.current_user_id() is not null);
create policy topic_laws_update on app.topic_laws for update
  using (app.current_user_id() is not null and status <> 'done')
  with check (app.current_user_id() is not null);
create policy topic_law_states_read on app.topic_law_states for select
  using (status = 'done' or app.current_user_id() is not null);
create policy topic_law_states_insert on app.topic_law_states for insert
  with check (app.current_user_id() is not null);
create policy topic_law_states_update on app.topic_law_states for update
  using (app.current_user_id() is not null and (status <> 'done' or done_at < now() - interval '90 days'))
  with check (app.current_user_id() is not null);
-- One comparison a user began (K-1193, decision 0969): only that user sees or adds to it.
alter table app.topic_law_runs enable row level security;
alter table app.topic_law_runs force row level security;
create policy topic_law_runs_read on app.topic_law_runs for select using (user_id = app.current_user_id());
create policy topic_law_runs_insert on app.topic_law_runs for insert with check (user_id = app.current_user_id());
create policy topic_law_runs_update on app.topic_law_runs for update
  using (user_id = app.current_user_id()) with check (user_id = app.current_user_id());

-- Saved chats (K-743, decision 0728): a thread belongs to one user, and a thread that reads
-- workspace data stays readable only while that user is still a member (for a guest, that client's
-- guest). Messages follow their thread. The nightly retention job deletes idle threads as
-- kestrel_ingest.
alter table app.ai_threads enable row level security;
alter table app.ai_threads force row level security;
alter table app.ai_messages enable row level security;
alter table app.ai_messages force row level security;
create policy ai_threads_read on app.ai_threads for select using (
  user_id = app.current_user_id()
  and (workspace_id is null or app.can_read(workspace_id, client_id)));
create policy ai_threads_insert on app.ai_threads for insert with check (
  user_id = app.current_user_id()
  and (workspace_id is null or app.can_read(workspace_id, client_id)));
create policy ai_threads_update on app.ai_threads for update
  using (user_id = app.current_user_id()
    and (workspace_id is null or app.can_read(workspace_id, client_id)))
  with check (user_id = app.current_user_id()
    and (workspace_id is null or app.can_read(workspace_id, client_id)));
create policy ai_threads_delete on app.ai_threads for delete using (
  user_id = app.current_user_id()
  and (workspace_id is null or app.can_read(workspace_id, client_id)));
create policy ai_threads_retention on app.ai_threads for delete to kestrel_ingest using (true);
create policy ai_messages_read on app.ai_messages for select using (
  user_id = app.current_user_id()
  and exists (select 1 from app.ai_threads t
               where t.id = thread_id and t.user_id = app.current_user_id()
                 and (t.workspace_id is null or app.can_read(t.workspace_id, t.client_id))));
create policy ai_messages_insert on app.ai_messages for insert with check (
  user_id = app.current_user_id()
  and exists (select 1 from app.ai_threads t
               where t.id = thread_id and t.user_id = app.current_user_id()
                 and (t.workspace_id is null or app.can_read(t.workspace_id, t.client_id))));
create policy ai_messages_update on app.ai_messages for update
  using (user_id = app.current_user_id()
    and exists (select 1 from app.ai_threads t
                 where t.id = thread_id and t.user_id = app.current_user_id()
                   and (t.workspace_id is null or app.can_read(t.workspace_id, t.client_id))))
  with check (user_id = app.current_user_id()
    and exists (select 1 from app.ai_threads t
                 where t.id = thread_id and t.user_id = app.current_user_id()
                   and (t.workspace_id is null or app.can_read(t.workspace_id, t.client_id))));
create policy ai_messages_delete on app.ai_messages for delete using (
  user_id = app.current_user_id()
  and exists (select 1 from app.ai_threads t
               where t.id = thread_id and t.user_id = app.current_user_id()
                 and (t.workspace_id is null or app.can_read(t.workspace_id, t.client_id))));
create policy ai_messages_retention on app.ai_messages for delete to kestrel_ingest using (true);

-- "Served N times": one bump per answer the read route served. Only the two counters, of done
-- answers the caller may read.
create or replace function app.ai_served(ids uuid[]) returns void
language sql volatile security definer set search_path = app, pg_temp as $$
  update app.ai_outputs set served_count = served_count + 1, last_served_at = now()
   where id = any(ids[1:50]) and status = 'done'
     and (visibility = 'public'
       or (visibility = 'private' and owner_user_id = app.current_user_id())
       or (visibility = 'workspace' and app.can_read(workspace_id, client_id)
           and (owner_user_id is null or owner_user_id = app.current_user_id())))
$$;

-- Share attribution and daily aggregation metrics (K-1238, decision 1005): backend-only counters
-- written exclusively through app.record_share_metric().
alter table app.share_metrics enable row level security;
alter table app.share_metrics force row level security;
create policy share_metrics_ingest_read on app.share_metrics for select to kestrel_ingest using (true);
create or replace function app.record_share_metric(
  p_content_type text,
  p_content_id text,
  p_channel text,
  p_event_kind text
) returns void
language sql volatile security definer set search_path = app, pg_temp as $$
  insert into app.share_metrics (day, content_type, content_id, channel, event_kind, count, updated_at)
  values ((now() at time zone 'utc')::date, p_content_type, p_content_id, p_channel, p_event_kind, 1, now())
  on conflict (day, content_type, content_id, channel, event_kind)
  do update set count = app.share_metrics.count + 1, updated_at = now()
$$;

------------------------------------------------------------------------------
-- 16. Grants: one writer per schema (AGENTS.md rule 2)
------------------------------------------------------------------------------

revoke all on schema os, ingest, core, app, ml from public;

grant usage on schema os to kestrel_scraper, kestrel_normalizer;
grant all on schema os to kestrel_scraper;
alter default privileges in schema os grant select on tables to kestrel_normalizer;

grant usage on schema ingest to kestrel_ingest, kestrel_normalizer, kestrel_ml, kestrel_web;
grant select, insert, update on all tables in schema ingest to kestrel_ingest, kestrel_normalizer;
grant select, insert on ingest.jobs to kestrel_web, kestrel_ml;            -- report and ML jobs
grant select on ingest.runs, ingest.freshness_targets, ingest.adapter_health to kestrel_web; -- health page
grant select (url, source, fetched_at, http_status) on ingest.raw_objects to kestrel_web; -- text read time (decision 0392)
grant select on ingest.runs to kestrel_ml;                               -- dashboard sources (K-11)
grant select on ingest.adapter_health to kestrel_ml;                     -- "Not current" on the national map (K-51)
grant delete on ingest.coverage to kestrel_ingest;                       -- a measure no longer computed (K-175)
grant select on ingest.coverage to kestrel_web;                          -- the Coverage page (K-176)

grant usage on schema core to kestrel_normalizer, kestrel_ingest, kestrel_ml, kestrel_web;
grant select, insert, update, delete on all tables in schema core to kestrel_normalizer;
grant select on all tables in schema core to kestrel_ingest, kestrel_ml, kestrel_web;
grant execute on function core.record_event(uuid, text, text, date, jsonb, bigint) to kestrel_normalizer;
grant execute on function core.record_rule_event(text, text, text, text, date, jsonb, bigint, uuid, uuid) to kestrel_normalizer;
revoke all on function core.record_follow_event(text, text, text, text, date, jsonb, bigint) from public;
grant execute on function core.record_follow_event(text, text, text, text, date, jsonb, bigint) to kestrel_normalizer;
grant delete on ingest.follow_matches to kestrel_ingest;
grant delete on ingest.statute_link_versions to kestrel_ingest, kestrel_normalizer;
grant select, insert, update on ingest.follow_checkpoints to kestrel_ingest;
grant usage on schema partman to kestrel_normalizer;
grant references (id) on core.event_keys to kestrel_web, kestrel_ingest;

grant usage on schema ml to kestrel_ml, kestrel_web;
grant select, insert, update, delete on all tables in schema ml to kestrel_ml;
grant select on all tables in schema ml to kestrel_web;
grant usage on schema ml to kestrel_ingest;                               -- workspace insights (K-16)
grant select on ml.predictions to kestrel_ingest;                         -- the "Biggest movers" panel
grant select on ml.dashboard_panels, ml.dashboard_figures, ml.district_maps to kestrel_ingest; -- coverage figures (K-175)
-- K-857: the backfill reads which bills have a current embedding (decision 0765).
grant usage on schema ml to kestrel_normalizer;
grant select (bill_id, version_id, model_version) on ml.bill_embeddings to kestrel_normalizer;

grant usage on schema app to kestrel_web, kestrel_ingest, kestrel_billing;
grant select, insert, update, delete on all tables in schema app to kestrel_web;
revoke update, delete on app.audit_log from kestrel_web;                  -- append-only
-- A saved view's workspace, maker, scope, and list never change: only its name, sharing, and
-- update time are writable (K-940).
revoke update on app.saved_views from kestrel_web;
grant update (name, shared, updated_at) on app.saved_views to kestrel_web;
revoke insert, update, delete on app.billing from kestrel_web;
revoke all on app.stripe_events from kestrel_web;
-- Two app tables hold no workspace data and have no row-level security, so the web role gets narrow grants:
-- stripe_events: none (kestrel_billing only). email_suppressions: insert only (bounce and unsubscribe webhooks).
revoke all on app.email_suppressions from kestrel_web;
grant insert on app.email_suppressions to kestrel_web;
revoke insert, update, delete on app.ws_pipeline from kestrel_web;
revoke update on app.deliveries from kestrel_web;
grant update (read_at) on app.deliveries to kestrel_web;              -- marking an in-app alert read
revoke all on app.rule_deliveries from kestrel_web;
grant select on app.rule_deliveries to kestrel_web;
grant update (read_at) on app.rule_deliveries to kestrel_web;
revoke insert, update, delete on app.delivery_rules from kestrel_web;     -- the dispatcher writes it
revoke update on app.workspaces from kestrel_web;
grant update (name, slug, deleted_at) on app.workspaces to kestrel_web;   -- plan changes come from Stripe only
grant select, insert, update on app.deliveries to kestrel_ingest;          -- the dispatcher
grant select, insert on app.delivery_rules to kestrel_ingest;             -- every matching rule (K-716)
grant select on app.alert_rules, app.watchlist_items, app.watchlists, app.users, app.email_suppressions, app.slack_connections to kestrel_ingest;
grant select on app.reports, app.workspaces, app.clients, app.memberships to kestrel_ingest; -- reports and the dispatcher
grant select on app.follows to kestrel_ingest;                            -- follow alerts stop on unfollow (K-38)
grant select on app.rule_follows, app.watchlist_rules to kestrel_ingest;  -- rule alerts (K-944)
grant select, insert, update on app.rule_deliveries to kestrel_ingest;
grant select on app.positions to kestrel_ingest;                          -- alert and report text (K-88)
grant select, insert, update, delete on app.ws_pipeline to kestrel_ingest;
grant update (status, object_key, finished_at) on app.report_runs to kestrel_ingest;
revoke insert, update, delete on app.ws_panels from kestrel_web;
grant select, insert, update, delete on app.ws_panels to kestrel_ingest;   -- workspace insights (K-16)
revoke insert, update, delete on app.ws_district_figures from kestrel_web;
grant select, insert, update, delete on app.ws_district_figures to kestrel_ingest;   -- the district map (K-239)
revoke insert, update, delete on app.ws_pipeline_daily from kestrel_web;
grant select, insert, update, delete on app.ws_pipeline_daily to kestrel_ingest;     -- the pipeline over time (K-242)
-- The team panel (K-242): who wrote a workspace note on a bill, and who logged a contact, and when.
grant select (workspace_id, bill_id, author_id, visibility, created_at) on app.notes to kestrel_ingest;
grant select (workspace_id, lobbyist_id, bill_id, created_at) on app.lobby_activity to kestrel_ingest;
-- Report runs (K-16): the web role inserts only what a request sets; the report worker reads runs,
-- queues scheduled ones, and records each outcome.
revoke insert, update, delete on app.report_runs from kestrel_web;
grant insert (id, workspace_id, report_id, job_id, input, requested_by) on app.report_runs to kestrel_web;
grant select on app.report_runs to kestrel_ingest;
grant insert (workspace_id, report_id, scheduled_for, job_id) on app.report_runs to kestrel_ingest;
grant update (job_id, last_error, render_ms) on app.report_runs to kestrel_ingest;
grant select, insert, update on app.billing, app.stripe_events to kestrel_billing;
grant select on app.workspaces to kestrel_billing;
grant update (plan) on app.workspaces to kestrel_billing;
grant insert on app.audit_log to kestrel_billing;
revoke all on function app.sign_in(text, citext, text) from public;
revoke all on function app.user_for(text) from public;
revoke all on function app.version_has_drafts(uuid, uuid[]) from public;
revoke all on function app.carryover_app_rows(uuid, uuid) from public;
revoke all on function app.create_workspace(citext, text) from public;
revoke all on function app.invitation_preview(bytea) from public;
revoke all on function app.my_invitations() from public;
revoke all on function app.accept_invitation_by_id(uuid) from public;
revoke all on function app.domain_workspaces(citext) from public;
revoke all on function app.join_by_domain(uuid, citext) from public;
grant execute on function app.sign_in(text, citext, text) to kestrel_web;
grant execute on function app.user_for(text) to kestrel_web;
grant execute on function app.carryover_app_rows(uuid, uuid) to kestrel_web;
grant usage on schema app to kestrel_normalizer;  -- only for app.version_has_drafts (K-184)
grant execute on function app.version_has_drafts(uuid, uuid[]) to kestrel_normalizer;
grant execute on function app.create_workspace(citext, text) to kestrel_web;
grant execute on function app.invitation_preview(bytea) to kestrel_web;
grant execute on function app.my_invitations() to kestrel_web;
grant execute on function app.accept_invitation_by_id(uuid) to kestrel_web;
grant execute on function app.domain_workspaces(citext) to kestrel_web;
grant execute on function app.join_by_domain(uuid, citext) to kestrel_web;
-- Bot tables (K-78): the web role never deletes a bot message and changes only its outcome; the
-- insights job clears raw_input after 30 days.
revoke update, delete on app.bot_messages from kestrel_web;
revoke update on app.channel_identities from kestrel_web;
grant update (verified_at) on app.channel_identities to kestrel_web;      -- a link is verified, never repointed
grant update (intent, parser, status, error) on app.bot_messages to kestrel_web;
grant select (received_at, raw_input), update (raw_input) on app.bot_messages to kestrel_ingest;
revoke all on function app.bot_senders(text, text) from public;
grant execute on function app.bot_senders(text, text) to kestrel_web;
-- Bring-your-own-model answers (K-700): the web role never deletes, and changes only what a claim
-- and its finish set; the served counters change only through app.ai_served().
revoke update, delete on app.ai_outputs from kestrel_web;
grant update (model, params, prompt_template, text_sha256, input_chars, text_chars, truncated, input_tokens,
  output_tokens, ms_first_token, ms_total, finish_reason, checks, body, status, claimed_at, facts_as_of, facts) on app.ai_outputs to kestrel_web;
revoke update, delete on app.ai_generations from kestrel_web;
grant update (output_id, model, status, error_kind, ms_total, input_tokens, output_tokens) on app.ai_generations to kestrel_web;
-- The law on any topic (K-1082): the web role never deletes, and changes only what a claim and its
-- finish set.
revoke update, delete on app.topic_laws, app.topic_law_states from kestrel_web;
grant select, insert on app.topic_laws, app.topic_law_states to kestrel_web;
grant update (label, plan, status, claimed_at, provider, model, done_at) on app.topic_laws to kestrel_web;
grant update (readings, sections, gaps, law_as_of, status, claimed_at, provider, model, done_at) on app.topic_law_states to kestrel_web;
-- Comparisons begun (K-1193): the web role counts calls on one, and changes nothing else.
revoke update, delete on app.topic_law_runs from kestrel_web;
grant select, insert on app.topic_law_runs to kestrel_web;
grant update (calls) on app.topic_law_runs to kestrel_web;
-- Saved chats (K-743, decision 0728): the web role owns a user's threads and messages; the nightly
-- retention job deletes idle threads (and their messages) as kestrel_ingest.
grant select, insert, update, delete on app.ai_threads to kestrel_web;
grant select, insert, update, delete on app.ai_messages to kestrel_web;
grant select (id, updated_at), delete on app.ai_threads to kestrel_ingest;
grant select (id), delete on app.ai_messages to kestrel_ingest;
revoke all on function app.ai_served(uuid[]) from public;
grant execute on function app.ai_served(uuid[]) to kestrel_web;
revoke all on app.share_metrics from kestrel_web;
grant select on app.share_metrics to kestrel_ingest;
revoke all on function app.record_share_metric(text, text, text, text) from public;
grant execute on function app.record_share_metric(text, text, text, text) to kestrel_web;
grant usage on all sequences in schema app to kestrel_web, kestrel_ingest, kestrel_billing;
grant usage on all sequences in schema core, ingest to kestrel_normalizer, kestrel_ingest;
grant usage on all sequences in schema ingest to kestrel_web, kestrel_ml;

-- Tables created by later migrations get the same grants. Run the migrations as the same owner role.
alter default privileges in schema core grant select, insert, update, delete on tables to kestrel_normalizer;
alter default privileges in schema core grant select on tables to kestrel_ingest, kestrel_ml, kestrel_web;
alter default privileges in schema ingest grant select, insert, update on tables to kestrel_ingest, kestrel_normalizer;
alter default privileges in schema ml grant select, insert, update, delete on tables to kestrel_ml;
alter default privileges in schema ml grant select on tables to kestrel_web;
alter default privileges in schema app grant select, insert, update, delete on tables to kestrel_web;
alter default privileges in schema core, ingest, app grant usage on sequences to kestrel_normalizer, kestrel_ingest, kestrel_web;
-- A new app table still needs its own row-level security policies; CI fails on an app table without them.

-- Worker roles run outside a user session, so they bypass app row-level security.
-- On Supabase, run these two lines as the postgres role.
alter role kestrel_ingest bypassrls;
alter role kestrel_billing bypassrls;

-- K-870, decision 0778. One first observation per feed item; failures have no fingerprint.
create table ingest.latency_probes (
  id uuid primary key default gen_random_uuid(),
  jurisdiction_id text not null,
  adapter text not null,
  source_url text not null,
  feed text not null,
  raw_object_id bigint references ingest.raw_objects,
  fingerprint text,
  status text not null check (status in ('baseline', 'seen', 'failed')),
  checked_at timestamptz not null,
  source_posted_at timestamptz,
  source_reported_at timestamptz,
  occurred_at timestamptz,
  check ((status = 'seen') = (source_posted_at is not null)),
  check ((status = 'failed') = (fingerprint is null)),
  unique (jurisdiction_id, adapter, feed, fingerprint)
);
create index latency_probe_match on ingest.latency_probes (jurisdiction_id, adapter, fingerprint);

create table ingest.latency_samples (
  sample_key text primary key,
  jurisdiction_id text not null,
  adapter text not null,
  event_type text not null,
  event_id bigint unique,
  bill_id uuid not null,
  probe_id uuid references ingest.latency_probes,
  raw_object_id bigint references ingest.raw_objects,
  occurred_on date,
  occurred_at timestamptz,
  ground_truth boolean not null default false,
  source_reported_at timestamptz,
  source_posted_at timestamptz,
  fetched_at timestamptz,
  detected_at timestamptz not null,
  queued_at timestamptz,
  delivered_at timestamptz
);
create index latency_window on ingest.latency_samples (detected_at, event_type);

create table ingest.latency_benchmark_runs (
  id uuid primary key default gen_random_uuid(),
  created_at timestamptz not null default now(),
  since timestamptz,
  until timestamptz not null,
  event_type text,
  summary jsonb not null
);
grant select, insert, update on ingest.latency_probes, ingest.latency_samples,
  ingest.latency_benchmark_runs to kestrel_ingest, kestrel_normalizer;
grant select on ingest.latency_benchmark_runs to kestrel_web;

-- K-874: partial index for /health latest overall latency benchmark lookup.
create index latency_benchmark_runs_overall
  on ingest.latency_benchmark_runs (created_at desc)
  where event_type is null;
