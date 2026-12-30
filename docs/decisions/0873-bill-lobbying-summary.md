# 0873: A bill's lobbying connections come from one stored row

## Context

On 2026-12-22 the Connections graph of H.R. 1 (2,714 organizations, 14,439 mentions) took 4 to 5
seconds in production, warm or cold. Three reads opened every filing on the bill. The one for
federal lobbyists read 104,000 blocks; at the 3 second limit it was cancelled, and the lobbyists
dropped out without a word. The bill page's panel uses the same reads. The bill page's Lobbying
section showed only the newest 100 organizations.

## Decision

1. **One row per bill.** `core.lobby_bill_summaries` holds, for each bill a lobbying report names,
   how many organizations, firms and federal lobbyists named it, and the top 8, 4 and 4 as the page
   shows them, with names, counts, newest period and link. The page reads it by primary key. A bill
   with no row is read with the bounded read of decision 0874: no report names the bill, which costs
   a few index lookups, or the rollup has not written its row yet.
2. **Same rollup, same rules.** The rows are filled per place, in batches, only for bills whose own
   digest changed (decisions 0859 and 0861). The bill part has its own version, `BILL_VERSION`. A
   new version recomputes only bill rows, and it does not wait for the 20-hour interval, so the
   first load after a deploy fills the table. A bill's row is made from the same copy of the
   mentions, posting times, lobbyists and names as its digest, taken in the run's one snapshot. Read
   live, a mention unlinked and linked again during a run could leave a wrong row under a right
   digest, and no later run would correct it. The place's fingerprint covers who is on each activity,
   so a lobbyist taken off one is noticed even when the filing's own row did not change.
3. **Same answers.** Lobbyists are counted as before: each report's newest filing only. Tests
   compare the rows with the three old queries. One thing was chance and is now fixed: when a firm
   has several reports that start on the same day, the link is the last address in order.
4. **An organization's bills** are read newest first and stop at ten. The exact total leaves out
   removed bills (decision 0844) with a small index of removed bills, `bills_removed`.
5. **A lobbyist's link to a bill** opens a report from the bill's newest period for that lobbyist,
   found through its own clients. For a federal lobbyist it was the last report posted, which could
   be a late amendment of an older quarter. A lobbyist's client list names one firm per client. When
   the lobbyist's report count for the quarter differs from what those firms filed, a second firm is
   missing from the list, and the link comes from a read of every report the lobbyist is on.
6. **The path finder's bill-to-lobbyist edge** takes its count from the lobbyist's stored list, as
   the lobbyist's own graph does, so the two always agree. The filings are counted only for a bill
   past the 500 the list holds.
7. **Every organization is reachable.** The Lobbying section shows 25 to a page through the site's
   pager. The page is in the address (`?lobbying=3`). The order is newest period, then id, the
   index's own order; it was newest period, then name. Only the page's rows are asked for, and the
   bill page is not loaded again. A page past the end is the last one and makes no new cache entry.
   The count and the page are one statement on `lobby_org_bills`, not the bill's row, because the
   rollup commits the two at different times. Each page carries a version, a hash of the ordered
   list, and pages after the first are cached under page 1's version. The section keeps the pages a
   reader has seen only while they are of one version. When an answer is of another, it starts them
   again from that answer and says under the rows that the list changed. An address past the end is
   answered `no-store`, so no public cache fills with made-up pages.
8. **The pager sits above the rows, not under them.** Rows differ in height, and the owner's rule is
   that quick clicks move nothing. Under the rows, holding the pager still would mean scrolling the
   window. The rows' box also never gets shorter while a reader pages. It can grow when a page has
   taller rows, which moves only what is below the list.

## Consequence

- Between a deploy and the rollup's next run, a bill's graph comes from decision 0874's bounded read,
  with its limits and its notes. Once the table is filled in production, that read (`readBillLobby`,
  `loadBoundedBillLobby` and the notes in `billEdges`) can go: no row will then mean no lobbying.
- A federal lobbyist's graph still reads a few thousand blocks for someone with over 100 clients in
  a quarter, and an agency's reads every organization that names it. Both grow with the lobbyist or
  the agency, not with the bill, and both answer well under 300 ms on the largest set we could seed.
