# 0044 Filters and sort on the public bill list

- Date: 2026-11-21
- Task: K-31

## Context

- K-31 adds filters and three sort orders to `/bills`. The filters are legislature, chamber, stage, subject, sponsor, and a last-action date range. The orders are latest action (the default), newest introduced, and bill number.
- Design spec section 4 asks for keyset paging and themed controls. It rules out native selects and date pickers. Section 2 says a filter change redraws only the list.
- The technical spec does not define these points:
  - which chamber a bill "is in"
  - which sponsors count
  - which subjects to offer
  - what "bill number" order means across legislatures and sessions
  - how dates are typed
- Decision 0037 already caches `/bills` without search words, keyed by state and page.

## Decision

- **Chamber means the origin chamber**, by kind (`lower` or `upper`). The control appears only for a legislature with two chambers. With no legislature chosen it reads House and Senate. A bill keeps its chamber after it crosses over, so "House bills" means bills that started in the House.
- **Sponsor means prime sponsor.** The menu lists current members of the chosen legislature who are the prime sponsor of at least one bill, by sort name, with party and district. A sponsor id in the address is accepted when it is a well-formed UUID, as on the person pages. A former member then shows by name.
- **Subjects come from `core.bills.subjects`.** The menu holds the 60 most common subjects of the current session, sorted by name. Only a subject in that menu is accepted, so a typed address cannot create cache entries. With no legislature chosen there is no subject menu.
- **Bill number order** is jurisdiction, bill type, base number, then id. Across sessions the same number sorts by id, which is stable but not by year. Choose a legislature to read one legislature's numbers in order.
- **Dates are typed text**, `YYYY-MM-DD` or `M/D/YYYY`, so there is no native picker.
  - A date applies when the field loses focus or on Enter.
  - A date that is not a real day is named in an error, and that bound is dropped.
  - A From date after the To date drops both, with an error.
  - A bill with no action yet never matches a date range.
- **"Enacted" is the eighth stage** in the stage menu, so "enacted into law" is one choice and needs no separate view.
- **Caching.**
  - Every list without search words goes through `sharedRead`.
  - The key holds only checked values: the sort, the legislature, the chamber, the stage, the subject, the sponsor UUID, the two dates, and the cursor.
  - The legislature is checked against those with bills, and the chamber and subject against that legislature's menus.
  - Any value that fails a check is dropped before the key is built, so junk query strings share the plain entry.
  - Searches go straight to the database and carry no total, because a count costs as much as the search.
- **Keyset paging for every order.** `billAfter` now reads the cursor bill's sort values in scalar subqueries, so Postgres starts the index scan at the cursor. Both orders by date use `coalesce(date, '-infinity')`, so bills with no date sort last and still page. The person pages use the same helper and get the same plan.
- **Indexes (migration 0004).** Plans were taken on a local database of 400,000 bills (20 legislatures, 4 sessions each):
  - **Before the indexes:**
    - every order was a sequential or bitmap scan plus a sort, taking 46 to 200 ms
    - a deep page was a 152 ms sequential scan
  - **After the indexes,** the first and deep pages take 0.2 to 0.7 ms on index scans. The new indexes are:
    - `bills_list_latest`, `bills_list_introduced`, and `bills_list_number`, plus a per-legislature version of the two date orders. Without the per-legislature index, the introduced order for one state filtered 967 rows (2.6 ms against 0.67 ms).
    - `bills_subjects` (GIN): a rare subject took 99 ms without it and 15 ms with it.
    - `bill_sponsors_person_bills`: a sponsor filter took 80 ms without it and 8 ms with it.
  - The total for all bills still costs about 90 ms. It sits in the shared cache.
- **Only the list redraws.**
  - The filter controls navigate with `router.push(..., { scroll: false })` in a transition.
  - The page keeps the scroll position, and `loading.tsx` does not show during the transition.
  - The list panel dims (`aria-busy`) until the new list arrives.
  - The controls sit in a plain GET form, so the page still works without scripts.
  - `Segmented` became a client component, to take an `onNavigate` handler.
  - `MenuSelect` now follows a changed default value, scrolls long menus, and jumps to an option when a letter is typed.

## Consequence

- A legislature with many subjects shows only its 60 most common in the menu. A rarer subject needs a search.
- Shared cache entries grow with the number of filter combinations people use. They stay bounded, because every key part is one of a known set, a UUID, a date, or a cursor, and the public rate limit caps the number of new keys per visitor.
- The seven new indexes add write cost to `core.bills` and `core.bill_sponsors` for the normalizer.
