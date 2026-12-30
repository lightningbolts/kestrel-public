-- Alembic revision k68_after_enactment: effective dates, expirations, and partial vetoes from
-- session laws (K-68, decision 0256; see the .py file).
-- The foreign keys take a share row exclusive lock on core.bills and core.bill_versions, which the
-- ingest jobs write nearly all the time. Wait out their transactions (decision 0063).
set local lock_timeout = '15min';
set local statement_timeout = '20min';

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

-- The same grants as schema.sql's "on all tables in schema core", in the same order, so the
-- schema drift check sees identical ACLs (default privileges would list them in another order).
revoke all on core.enactments, core.enactment_dates, core.vetoed_sections
  from kestrel_normalizer, kestrel_ingest, kestrel_ml, kestrel_web;
grant select, insert, update, delete on core.enactments, core.enactment_dates, core.vetoed_sections
  to kestrel_normalizer;
grant select on core.enactments, core.enactment_dates, core.vetoed_sections
  to kestrel_ingest, kestrel_ml, kestrel_web;

-- The date alerts (B7): one event on the day a law or some of its sections take effect or expire.
-- Added not valid, then validated, so the check does not hold a write lock while it reads every key.
alter table core.event_keys drop constraint event_keys_type_check;
alter table core.event_keys add constraint event_keys_type_check check (type in (
    'bill.introduced', 'action.added', 'action.removed', 'stage.changed', 'version.added',
    'sponsor.changed', 'vote.recorded', 'amendment.changed', 'hearing.scheduled', 'hearing.changed',
    'fiscal_note.added', 'bill.enacted', 'bill.vetoed', 'bill.removed',
    'law.effective', 'law.expires')) not valid;
alter table core.event_keys validate constraint event_keys_type_check;
