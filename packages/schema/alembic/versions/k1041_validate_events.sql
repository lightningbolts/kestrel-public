-- Alembic revision k1041_validate_events (K-1041, decision 0911; see the .py file).
-- VALIDATE takes a share update exclusive lock: readers and writers go on while it reads the rows.
set local lock_timeout = '10s';
set local statement_timeout = '20min';

alter table core.event_keys validate constraint event_keys_type_check;
alter table core.lobby_bill_links validate constraint lobby_bill_links_via_check;

-- Last, since these builds hold off the lobbying loaders' writes, and only for their own length.
-- The reports of a registration, so a check that reads a changed one looks at its reports alone.
create index lobby_reports_registration on core.lobby_reports (registration_id)
  where registration_id is not null;
-- A bill's registrations, for its Lobbying section: a few rows beside thousands of report links.
create index lobby_bill_links_registrations on core.lobby_bill_links (bill_id)
  where via = 'registration';
