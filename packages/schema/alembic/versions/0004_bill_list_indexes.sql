-- Alembic revision 0004: indexes for the public bill list's filters and sorts (K-31).
-- docs/decisions/0044-bill-filters.md has the query plans that called for each one. Every list
-- reads bills that are still published, in one of three orders, each ending in the id so the
-- keyset cursor (apps/web/lib/paging.ts) starts the scan at the last bill shown.

-- Latest action first, bills with no action last: every legislature, and one legislature.
create index bills_list_latest on core.bills
  ((coalesce(last_action_on, '-infinity'::date)) desc, identifier, id) where removed_at is null;
create index bills_list_latest_jur on core.bills
  (jurisdiction_id, (coalesce(last_action_on, '-infinity'::date)) desc, identifier, id) where removed_at is null;

-- Newest introduced first.
create index bills_list_introduced on core.bills
  ((coalesce(introduced_on, '-infinity'::date)) desc, identifier, id) where removed_at is null;
create index bills_list_introduced_jur on core.bills
  (jurisdiction_id, (coalesce(introduced_on, '-infinity'::date)) desc, identifier, id) where removed_at is null;

-- Bill number order, grouped by legislature.
create index bills_list_number on core.bills (jurisdiction_id, bill_type, base_number, id) where removed_at is null;

-- The subject filter (bills.subjects @> array[...]).
create index bills_subjects on core.bills using gin (subjects);

-- The sponsor filter, and a person's sponsored bills (apps/web/lib/data/people.ts).
create index bill_sponsors_person_bills on core.bill_sponsors (person_id, kind) where removed_on is null and person_id is not null;
