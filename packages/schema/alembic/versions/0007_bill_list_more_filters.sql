-- Alembic revision 0007: more filters and orders on the public bill list (K-49).
-- docs/decisions/0059-more-bill-filters.md has the query plans. Like 0004, every list index covers
-- bills that are still published and ends in the id, so the keyset cursor (apps/web/lib/paging.ts)
-- starts the scan at the last bill shown. A btree reads backward too, so "title" and "title-desc"
-- share one index; the oldest-first date orders need their own, because a missing date sorts last
-- in both directions.

-- Production runs migrations with a 2 minute statement timeout and an 8 s lock timeout. The first
-- deploy of this revision ran past the statement timeout, and the second gave up after a minute
-- waiting for its lock: the 50-state load keeps write transactions open on core.bills for up to
-- about 6 minutes. So wait up to 15 minutes for writers to finish (decision 0063), and allow 20
-- for the work. The rewrite comes first, so the new indexes build once instead of being built
-- and then rebuilt by the rewrite.
set local lock_timeout = '15min';
set local statement_timeout = '20min';

-- Search words also match the bill's subjects. array_to_string is only stable, so a generated
-- column needs this immutable wrapper; on text[] its result never depends on a setting.
create function core.subjects_text(subjects text[]) returns text
  language sql immutable parallel safe
  return array_to_string(subjects, ' ');

alter table core.bills alter column search set expression as (
  setweight(to_tsvector('english', identifier), 'A') ||
  setweight(to_tsvector('english', title), 'B') ||
  setweight(to_tsvector('english', coalesce(description, '')), 'C') ||
  setweight(to_tsvector('english', core.subjects_text(subjects)), 'C'));

-- Earliest last action and oldest introduced: every legislature, and one legislature.
create index bills_list_earliest on core.bills
  ((coalesce(last_action_on, 'infinity'::date)), identifier, id) where removed_at is null;
create index bills_list_earliest_jur on core.bills
  (jurisdiction_id, (coalesce(last_action_on, 'infinity'::date)), identifier, id) where removed_at is null;
create index bills_list_oldest on core.bills
  ((coalesce(introduced_on, 'infinity'::date)), identifier, id) where removed_at is null;
create index bills_list_oldest_jur on core.bills
  (jurisdiction_id, (coalesce(introduced_on, 'infinity'::date)), identifier, id) where removed_at is null;

-- Title A to Z (and, read backward, Z to A), on the title the list shows, cut to 200 characters.
create index bills_list_title on core.bills
  ((left(coalesce(short_title, title), 200)), id) where removed_at is null;
create index bills_list_title_jur on core.bills
  (jurisdiction_id, (left(coalesce(short_title, title), 200)), id) where removed_at is null;

-- One session: every order again, so a session filter never scans the legislature's other sessions.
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
create index bills_list_number_session on core.bills
  (session_id, bill_type, base_number, id) where removed_at is null;

-- The bill type filter (bills.classification @> array[...]).
create index bills_classification on core.bills using gin (classification);
