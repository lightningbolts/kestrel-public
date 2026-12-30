-- Alembic revision 0023: where a merged profile went, and which importer wrote a role
-- (decision 0107).
set local lock_timeout = '15min';

-- Set only on a profile the merge repair kept because app or ml rows point at it: the profile
-- that holds the person's record now.
alter table core.people add column merged_into uuid references core.people on delete set null;

-- Null: written by a people import (Open States, congress-legislators), which owns the
-- person's role list. 'wa-wslws': written by the Washington roster, kept by those imports.
alter table core.person_roles add column source text check (source in ('wa-wslws'));
