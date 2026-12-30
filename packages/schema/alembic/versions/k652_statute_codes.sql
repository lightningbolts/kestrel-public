-- Alembic revision k652_statute_codes (K-652, decision 0662; see the .py file).

-- The code list the web serves. One row per jurisdiction whose code Kestrel stores, written by
-- the normalizer when that jurisdiction's load finishes (rule 2; the web role reads only). The
-- adapter's own registry is the source: adding a state writes this row, and /law, /law/<abbr>,
-- and its part and section pages appear with no web change. section_count is the number of live
-- section nodes; a code with zero sections is not listed on the hub.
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

-- Washington and the U.S. Code are the two codes already stored: seed them, with the section
-- count each has now, so the hub shows them before their next load. A fresh database has no
-- nodes, so both counts are zero there and the hub lists no code until a load writes one.
insert into core.statute_codes
  (abbr, jurisdiction_id, name, short, prefix, source, time_zone, home_url, slug_prefix,
   section_count)
values
  ('wa', 'ocd-jurisdiction/country:us/state:wa/government', 'Revised Code of Washington', 'RCW',
   'RCW', 'wa-rcw', 'America/Los_Angeles', 'https://app.leg.wa.gov/rcw/', 'RCW',
   (select count(*) from core.statute_nodes n
     where n.jurisdiction_id = 'ocd-jurisdiction/country:us/state:wa/government'
       and n.level = 'section' and n.removed_at is null)),
  ('us', 'ocd-jurisdiction/country:us/government', 'United States Code', 'U.S. Code', 'U.S.C.',
   'us-code', 'America/New_York', 'https://uscode.house.gov/', 'US',
   (select count(*) from core.statute_nodes n
     where n.jurisdiction_id = 'ocd-jurisdiction/country:us/government'
       and n.level = 'section' and n.removed_at is null));

-- The same grants as schema.sql's "on all tables in schema core", in the same order, so the
-- schema drift check sees identical ACLs. Only the normalizer writes; the web role reads.
revoke all on core.statute_codes from kestrel_normalizer, kestrel_ingest, kestrel_ml, kestrel_web;
grant select, insert, update, delete on core.statute_codes to kestrel_normalizer;
grant select on core.statute_codes to kestrel_ingest, kestrel_ml, kestrel_web;
