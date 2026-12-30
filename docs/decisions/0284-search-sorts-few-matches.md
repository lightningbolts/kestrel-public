# 0284 A filtered list with few matches sorts them instead of walking every bill

- Date: 2026-11-28
- Task: K-196

## Context

The owner asked that every action on the site take under a second. On 2026-11-28 two kinds of bill list were far slower than that in production:

- **Searches.** A search is never cached (decision 0035): its words rarely repeat. `pg_stat_statements` showed the list's search query averaging 29 to 55 seconds, and 46 seconds at best for a search shaped like a bill number across every legislature.
- **Filters on a large legislature.** `/bills?state=us&stage=introduced` took 43 seconds and `&chamber=upper` took 17 seconds on a cache miss. Each new set of filters is a new cache entry, so the first reader of each one pays this.

Both run the same query: filter, order by the list's sort key, and stop at one page. Postgres can't tell how many bills the filters keep, so it walked the order's index (`bills_list_latest`, or `bills_list_latest_jur` for one legislature) and tested each bill as it went. For "SB 1" across every legislature, 1,555 of 1.4 million bills match, and the walk reads most of the table. For Congress's introduced bills, Postgres expected 1,099 matches and found 53, so the walk read nearly all of Congress's 39,535 bills. Reading the matches from the filters' own indexes (`bills_search`, `bills_identifier_compact`, `bills_base_number`, `bills_jur_stage`) and sorting them reads only those bills: 98 pages for Congress's introduced bills.

The walk is still the right plan when the matches are common ("tax" in New York: 26 matches in the first 289 bills, 0.6 seconds cold), because sorting every match would read tens of thousands of bills.

## Decision

- Before a list filtered by more than its legislatures and session, `listBills` counts the matches with `select count(*) from (select 1 from core.bills b where <filters> limit 2001)`. With no order and no join, Postgres reads the filters' indexes for a rare filter, or stops after 2,001 rows of a common one.
- With 2,000 or fewer matches, the list reads those bills once (`with m as materialized`), joins the jurisdiction and session, and sorts them. With more, it sends the same query as before.
- A list chosen only by legislature or session is unchanged: every bill matches, and the walk finds a page at once.
- The count costs one more round trip on a filtered list's cache miss.
- `plan: "sort" | "walk"` forces one plan, so the tests check that both give the same pages in every order.

## Consequence

- A rare search, a bill number, or a narrow filter reads only its matches and sorts them instead of walking every bill. That takes a fraction of a second when the pages are in memory, and a second or two while data loads keep the disk busy.
- A filtered list with more than 2,000 matches still walks the index. It is fast while the matches are dense in the order. A list whose many matches all sort late, such as a common word filtered to an old date range, can still be slow. A later task may add the date range to the count.
- The total of a searched list is still not shown (decision 0275), so for a search the count only chooses the plan.
