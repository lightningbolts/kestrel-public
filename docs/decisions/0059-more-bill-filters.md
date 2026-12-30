# 0059 More filters and orders on the public bill list

- Date: 2026-11-22
- Task: K-49

## Context

- StatePulse let a reader narrow its bill feed by bill type and session, by any sponsor, and sort it more ways than Kestrel's `/bills` (decision 0044, K-31). K-49 closes that gap.
- The technical spec does not define:
  - what a bill type is
  - which sessions a reader may pick
  - what "any sponsor" counts
  - how the new orders treat a bill with no date
  - what search covers beyond the title
- K-31's rules still hold:
  - all state in the address
  - checked values only in the shared cache key
  - keyset paging with one index per order
  - no plan with a sort step or a sequential scan on `core.bills`

## Decision

- **Bill type is the Open Civic Data classification** in `core.bills.classification`.
  - The menu offers a fixed list of 16 classifications (`BILL_TYPES` in `apps/web/lib/bill-filters.ts`), and only those that have bills: in the chosen legislature, or anywhere with none chosen (a shared read).
  - The address carries a slug (`type=joint-resolution`).
  - A bill matches when its classification includes the type, so `['appropriation', 'bill']` is both an appropriation and a bill.
  - Production holds bill, resolution, concurrent resolution, appointment, joint resolution, appropriation, concurrent memorial, memorial, joint memorial, and constitutional amendment. Memorials stay three types, as the sources publish them.
  - The sentence names the type in place of "bills" ("Washington joint memorials ...").
- **Session.** The session is a session identifier of the chosen legislature (`session=2025-2026`).
  - The menu lists that legislature's sessions that have bills, newest first, with counts. It appears only when there are two or more, or when the address names one.
  - A session in the address is accepted only when it is in that menu, and it is dropped when the legislature changes.
- **Any sponsor.** A segmented control beside the sponsor menu switches between "Prime only" (the default) and "Any role" (`role=any`).
  - "Any role" counts prime sponsors and cosponsors, and never requesters (agency request), which are not legislators' sponsorships.
  - The menu lists the current members who are prime sponsor of a bill. With "Any role" it also lists members who only cosponsor. Each option's help line gives both counts.
  - The role is in the cache key only when a sponsor is chosen. The person-to-bills index from 0004 (`bill_sponsors_person_bills`, on person and kind) serves both roles.
- **Seven orders.** The orders are:
  - latest action (the default)
  - earliest action
  - newest introduced
  - oldest introduced
  - bill number
  - title A to Z
  - title Z to A

  With seven choices the sort is a Select, not a Segmented control (design spec section 4 allows 2 to 5 segments). It still sits at the head of the list.
  - **Bills with no date sort last both ways.** The oldest-first orders use `coalesce(date, 'infinity')`, so they need their own indexes. A backward scan of the newest-first index would put them first.
  - **Title** is the title the list shows (`coalesce(short_title, title)`), cut to 200 characters so a long title always fits a btree entry. Ties break on the id. Title Z to A reads the same index backward. The database collation (`en_US.UTF-8`) ignores case, so "an act" and "An Act" sort together.
  - The oldest-introduced order shows the introduction date under the bill number, like newest introduced.
- **Session scope.** A session belongs to one legislature, so with a session the query filters on `session_id` alone, not also on `jurisdiction_id`.
  - With both conditions, Postgres multiplied their shares, expected about 250 of a session's 5,000 rows, and chose a bitmap scan and a sort: 6.5 to 10.7 ms per page on the benchmark below.
  - With the session alone it reads the per-session index in order: 0.24 to 1.15 ms.
  - Within one legislature or session, bill number order is type, number, id (the legislature column is the same on every row). So the per-session number index can serve it, and the cursor compares those three columns only.
- **Search covers subjects.** The `search` generated column adds the subjects at weight C, through `core.subjects_text()`, an immutable wrapper around `array_to_string`.
  - The migration uses `alter column ... set expression` (Postgres 17), which rewrites `core.bills` once. On production's 36,000 bills (57 MB) that is a few seconds.
  - The existing GIN index `bills_search` keeps the search indexed. Cmd-K search reads the same column, so it now matches subjects too.
  - There are no stored plain summaries yet (`core.summaries` is empty), so search does not read them. When summaries arrive, they belong in the same vector or in a precomputed per-bill column, not in a join at query time.
- **Indexes (migration 0007).** These are 13 indexes on `core.bills`:
  - Oldest-first by date (last action and introduction), each for every legislature and for one: 4.
  - Title, for every legislature and for one: 2.
  - Every order for one session: 6.
  - A GIN index on `classification`: 1.
- **Plans.** Measured on a local database of 400,000 bills (20 legislatures, 4 sessions of 5,000 each), with the SQL `listBills` builds, first page and a deep page:
  - Every legislature: each order reads its `bills_list_*` index, 0.26 to 1.6 ms. The first query of a run took 4.5 ms on a cold cache.
  - One legislature: each order reads its `_jur` index, or `bills_list_number`, 0.22 to 0.55 ms.
  - One session: each order reads its `_session` index, 0.24 to 1.15 ms. The only sequential scan is on `core.sessions`, which holds 80 rows there and 21 in production. Postgres prefers a sequential scan to an index on a table that small.
  - Bill type: joint memorial (2 percent of bills) 1.9 to 2.8 ms, and resolution in one legislature 0.7 ms, both as filtered ordered index scans.
  - A subject word in search: 0.5 to 0.7 ms.
  - The count for one session: 6 ms. It sits in the shared cache.
- **Tests.** `apps/web/test/bill-filters.test.ts`, with sorts and sequential scans priced out, checks that every order, in all three scopes (every legislature, one, one session), on the first and a deep page, has no Sort node and reads a `bills_list_` index, and that a session scope reads a `_session` index.

## Consequence

- `core.bills` now carries 17 list indexes. That adds write cost for the normalizer on every changed bill, measured in index entries and not in round trips. Production's 57 MB table grows by roughly the size of its current list indexes again.
- A legislature with one session shows no session menu.
- Bill types are a closed list in code. A new classification from a source does not appear in the menu until it is added to `BILL_TYPES`.
- The sort is now a menu, so it needs one more click than the old segmented control. Without scripts, the GET form keeps the chosen sort in a hidden field. But the sort, like the other menus, needs scripts to change.
