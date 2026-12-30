# 0658 A list's total never fails its page

- Date: 2026-12-08
- Task: K-647. Builds on decision 0275 (the bill total is its own read beside the page), decision 0287 (a stored shared read is served when the database fails), and decision 0500 (the 2 s web statement ceiling).

## Context

`/bills` reads its total ("Bills 1 to 50 of 159,000.") with `countBills`, on its own connection beside
the page's rows (decision 0275). A list filtered by more than legislature and session is counted live
over `core.bills`. In production on 2026-12-08, `chamber=upper&type=bill` was a parallel scan of about
400,000 bills, 5.3 s cold. The 2 s ceiling cancelled it, and the cancelled count failed the whole
page with HTTP 500, though the rows had read in 0.14 s. Eighteen common filters failed this way
whenever their total was not already cached.

## Decision

A total that only labels a list is optional. `lib/optionalTotal.ts` runs the total's read and returns
null when it throws: a statement timeout or any other database error. It logs one warning naming the
page and the error code, and lets Next.js control flow (not found, redirect) through.

- A failed total is never stored. The read throws inside `sharedRead`, so the cache keeps what it had:
  nothing, or an older total, which is still served (decision 0287). The next reader tries again.
- The page's rows are never read through it. A failure of the rows still fails the page.
- With no total, `rangeSummary` writes "Bills 1 to 50." and the filter sentence has no number, as for
  a search today.

Where it applies (checked 2026-12-08):

| Page | Total | Rule |
| --- | --- | --- |
| `/bills` | `countBills`, beside the rows | Optional: read through `optionalTotal` |
| `/hearings` | `hearingTotals`, the line under the title | Optional: read through `optionalTotal` |
| `/law`, `/dashboards` (Law hub) | `countBills({})`, the stored counts (decision 0148) | Stored path, no live filter; a headline figure, left as is |
| `/votes`, `/executive-orders`, `/people` | A live count in the same read as the rows | Not optional: their numbered pages need the last page (`clampedPage`) |
| `/people/[id]` | `countSponsoredBills`, one member's sponsor rows | Not optional: it decides "sponsor records not loaded"; an index read of one member |
| `/law/[state]`, `/law/[state]/[cite]` | Bills linked to the statute subtree (K-642) | Not optional: the page's own heading; bounded by one code's sections |
| `/dashboards/range/[abbr]`, `/dashboards/figures/[id]` | Stored with the figure by the dashboards job | Precomputed |
| Workspace folders, lists, conflicts | Counted in memory from rows a team tracks | No live count |

## Consequence

A slow total costs the page its "of N" until the count can be answered, never the page. The read still
waits up to the 2 s ceiling before it gives up, so such a page is slow; K-647's second part counts the
common filters from stored counts so their totals come back and stay under the ceiling.
