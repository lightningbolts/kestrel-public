-- Alembic revision k34_search: indexes for the global search (docs/decisions/0041).
-- A bill number matches the key in every session and state, so the lookup leads on base_number.
create index bills_base_number on core.bills (base_number);
-- Committee names, matched with ILIKE and word similarity like core.people and core.orgs.
create index committees_name_trgm on core.committees using gin (name gin_trgm_ops);
