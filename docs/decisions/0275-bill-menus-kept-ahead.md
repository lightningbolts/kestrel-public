# 0275 The bill list's sponsor and subject menus kept ahead of time

- Date: 2026-11-27
- Task: K-190

## Context

The owner said that choosing a legislature on `/bills` took 5 to 10 seconds, and asked that every action take under a second. On 2026-11-27 a cold `/bills?state=…` took 1.5 to 3.9 seconds to finish from the US west coast, and 0.35 to 0.5 seconds warm. `pg_stat_statements` and `EXPLAIN (ANALYZE, BUFFERS)` on production showed where a cold view spent its time:

| Read | Mean (pg_stat_statements) | Measured cold |
| --- | --- | --- |
| A legislature's sponsor menu: each current member's sponsorships, counted bill by bill | 2.1 s | 4.7 s for Illinois (61,737 bill lookups) |
| Its subject menu: every bill of the current session | 1.2 s | 1.7 s for New York (25,531 bills) |
| The page of 50 bills | | 0.1 s |
| The list's total with a filter other than legislature or session | | up to 1.5 s |

The menus are cached per legislature (decision 0035) and served stale for up to an hour (decision 0062), so a reader pays this only on the first view of a legislature in an hour. With 54 legislatures and light traffic that is most views of any legislature but the busiest. When an ingest backfill loads the database (256 MB of shared buffers for 14 GB of data), the same reads take several times longer, which matches the reported 5 to 10 seconds.

The page also read the menus of several chosen legislatures one after another, and counted the list's total on the page's connection after the page of bills.

AGENTS.md rule 25 says no page runs a heavy query when a user opens it. Decision 0148 already keeps each session's bill count and bill types in `ml.bill_counts`.

## Decision

- **`ml.bill_menus`.** One row per legislature: the current session it counted (`currentSession`'s choice), its 60 most used subjects with their bills, and every person with a live primary sponsorship or cosponsorship of its bills, with both counts. The dashboards job writes it in `count_menus`, in the same transaction as the legislature's `ml.bill_counts` rows, so it is recounted at the same times (decision 0146) and recounts a legislature with bills and no row. The counts are the ones the page counted live; a test checks the two agree.
- **The page reads the stored counts.** The subject menu uses the stored subjects when they are of the current session; otherwise, and before a legislature's first count, it counts live as before. The sponsor menu still reads the current members, their parties, and their districts live (a few hundred indexed rows), and joins their counts from the stored row; a member with no stored sponsorship leaves the menu, as before.
- **Several legislatures' menus are read at once**, each on its own connection.
- **The total is its own shared entry**, read on its own connection at the same time as the page of bills. Its key is the list's filters without the order or the page, so paging and reordering reuse one count. Searches still carry no total.

## Consequence

- A cold menu read is one primary-key row plus the current members, instead of seconds of counting. Illinois's count moves to the job: 1.3 seconds once an hour when it changes, instead of 4.7 seconds for a reader.
- A menu's help line ("Prime sponsor of 12 bills") can lag the bills by up to an hour, like the totals in decision 0148. The bills in the list are always live.
- A sponsor menu now lists a member with stored counts only; a member who sponsored their first bill since the last count joins the menu at the next count.
- The database's size against its memory is still the main cause of slow cold reads anywhere on the site. A larger Supabase compute size would let most of `core.bills` and its indexes stay in memory; that is the owner's cost decision.
