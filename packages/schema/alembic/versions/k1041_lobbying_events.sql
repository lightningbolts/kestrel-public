-- Alembic revision k1041_lobbying_events: the lobbying.reported and testimony.added event types, and
-- registration links (K-1041, decision 0911; see the .py file).
-- Both tables are written by live adapters, and dropping a constraint takes an exclusive lock that
-- lasts until this transaction ends. So nothing here reads a row: the constraints are added not
-- valid, and k1041_validate_events checks the stored rows in its own transaction. Fail after 10
-- seconds waiting rather than queue every adapter behind the wait.
set local lock_timeout = '10s';

-- In the order the lobbying loaders take them (a filing's links, then its events), so the two
-- never wait on each other.
alter table core.lobby_bill_links drop constraint lobby_bill_links_via_check;
alter table core.lobby_bill_links add constraint lobby_bill_links_via_check
  check (via in ('testimony', 'report', 'registration')) not valid;

alter table core.event_keys drop constraint event_keys_type_check;
alter table core.event_keys add constraint event_keys_type_check check (type in (
    'bill.introduced', 'action.added', 'action.removed', 'stage.changed', 'version.added',
    'sponsor.changed', 'vote.recorded', 'amendment.changed', 'hearing.scheduled', 'hearing.changed',
    'fiscal_note.added', 'bill.enacted', 'bill.vetoed', 'bill.removed',
    'law.effective', 'law.expires', 'lobbying.reported', 'testimony.added')) not valid;
