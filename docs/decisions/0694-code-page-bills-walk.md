# 0694 Pick a code page's bills by walking the bills newest first

- Date: 2026-12-09
- Task: K-714
- Builds on: decision 0686 (the code bill list, `core.statute_code_bills`), decision 0687 (read-efficiency rules)

## Context

A code's page (`/law/<state>`) lists the newest bills that change the code, 50 a page. K-694 stored
the code's bills in `core.statute_code_bills` so the page would not count every link. The page's
pick still started from that list: it read every listed bill from `core.bills` to sort them by last
action, then kept 50. That is 10,065 bill reads for Texas and 30,755 for New York, about 1 s on a quiet
database (1,064 ms for Texas, measured 2026-12-09), and over the web role's 2 s statement timeout
under load: `/law/tx`, `/law/ky`, `/law/ca` and `/law/ny` returned 500 that day.

## Decision

The pick walks the state's bills newest first through `bills_list_latest_jur` (`bills_list_latest_session`
when the page shows one session), which holds the page's order, and keeps each bill on the code's
list (one probe of `statute_code_bills_pkey`). It stops when it has the page. Codes list 45 to 80% of
their state's bills, so it reads little more than the page: 74 bills for a 51-bill Texas page, 6.6 ms.
A code with no listed bills (DC and Indiana have no bill text sections) returns at once, by a one-time
check, instead of walking every bill.

The new pick reads only the code's own jurisdiction's bills. The old one did not filter by
jurisdiction, but the list holds no other: the links pass reads only bills of the code's jurisdiction
(`statutes/store.py`, `b.jurisdiction_id = %s`), and production had no other on 2026-12-09.

## Consequence

The page's bills are the same, in the same order: a test compares the old SQL and the new pick for
every session filter, excluded session, page size and cursor. The count above the list is unchanged.
A state whose code lists few of its bills would walk further before filling a page; none does today.
