# 0874 The lobbying read on a bill's connections is bounded

- Date: 2026-12-22
- Task: K-977. Builds on decision 0844.
- Changed by decision 0873 (K-976): a bill with a stored row is drawn from that row, over every
  filing, with its individual lobbyists and without these notes. The read below serves only a bill
  with no stored row, and goes once the table is filled.

## Context

On H.R. 1 (2,714 organizations, 14,439 LDA bill mentions) one uncached connections graph, and the
bill page's panel, read about 109,000 blocks in 4 to 5 seconds. The individual federal lobbyist
read was 104,000 of them.

## Decision

1. **One bounded read for organizations and firms.** It takes at most 300 rows of
   `core.lobby_org_bills` for the bill, newest period first (the order of
   `lobby_org_bills_bill`), and ranks the 8 organizations and 4 firms from those. The
   organization total is a count on the same index.
2. **Individual federal lobbyists only up to 200 mentions.** A bill with more goes without them.
3. **An ordinary bill is unchanged.** Under both limits the graph is what it was. About 50 bills
   pass the first limit and about 385 the second.
4. **A busy bill says so**, in the map's note line and the bill page's panel, naming the bill: the
   shown organizations and firms are the ones with the most filings among the 300 that reported
   most recently, out of the total; individual lobbyists are left out of the bill's own results. No firm total is shown
   past the first limit. A link opens the bill page's Lobbying section, which lists every
   organization, 25 to a page (decision 0873).
5. **One shared entry per bill** (`sharedRead`, five minutes fresh, no tags, like the bill's
   Lobbying section) serves the graph, the path finder, and the panel. It reads on the request's
   own connection. A read that failed in part is drawn once and not stored.

6. **Tied filings have one order.** When a firm's newest reports share a start day, the link is
   the last by address, and never a missing one. The old query left the choice to chance.

## Consequence

- Measured in production, read only, 2026-12-22: H.R. 1 reads 914 blocks in 228 ms and H.R. 8800
  684 blocks in 428 ms, the second mostly from disk.
- The graph of a busy bill may miss an organization with many older filings.
- A stale entry's refresh runs on the reader's connection, so that one request waits for it
  (under a second at H.R. 1's size).
- Lobbying on a graph can be up to five minutes behind the rollup; its source time is stored with
  it, so the as-of shown is the data's own.
