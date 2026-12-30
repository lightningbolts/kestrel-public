-- Alembic revision 0021: the roll call that replaced a retired copy (decisions 0014 and 0095).
set local lock_timeout = '15min';

-- Set only on a row with removed_at: the live row that holds the same roll call now.
alter table core.votes add column replaced_by uuid references core.votes on delete set null;

-- The vote page and the People feed look a live vote's replaced copies up by it.
create index votes_replaced_by on core.votes (replaced_by) where replaced_by is not null;
