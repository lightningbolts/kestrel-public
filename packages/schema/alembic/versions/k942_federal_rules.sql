-- The federal Register's rulemaking identifiers, comment links, and joint-agency links (K-942,
-- decision 0843). K-938's filing tables could not hold the RIN and docket arrays rulemakings
-- group by, the comment URL, the action line, or more than one agency per filing.
set local lock_timeout = '10s';
set local statement_timeout = '10min';

alter table core.rule_filings
  add column action text,
  add column comment_url text,
  add column regulation_id_numbers text[] not null default '{}',
  add column docket_ids text[] not null default '{}';
create index rule_filings_rins on core.rule_filings using gin (regulation_id_numbers);
create index rule_filings_dockets on core.rule_filings using gin (docket_ids);

create table core.rule_filing_agencies (
  id uuid primary key default uuid_v7(),
  filing_id uuid not null references core.rule_filings on delete cascade,
  agency_id uuid not null references core.agencies on delete cascade,
  ordinal smallint not null check (ordinal >= 1),
  unique (filing_id, agency_id),
  unique (filing_id, ordinal)
);
create index rule_filing_agencies_agency on core.rule_filing_agencies (agency_id);

-- The same grants as schema.sql's "on all tables in schema core", in the same order (K-942).
revoke all on core.rule_filing_agencies
  from kestrel_normalizer, kestrel_ingest, kestrel_ml, kestrel_web;
grant select, insert, update, delete on core.rule_filing_agencies to kestrel_normalizer;
grant select on core.rule_filing_agencies to kestrel_ingest, kestrel_ml, kestrel_web;
