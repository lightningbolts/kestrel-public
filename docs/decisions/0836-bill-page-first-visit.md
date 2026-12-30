# 0836 The first visit to a bill page

## Context

A first signed-out visit to a public bill page took 1.1 to 2.6 s. Decision 0831 left the cause open: the page had only been read, not profiled. K-935 measured the live site on 2026-12-22, read-only.

**It is waiting, not CPU.** A tail of the live Worker on ten bills not visited recently showed 83 to 152 ms of CPU (one bill 375 ms) inside 1158 to 1792 ms of wall time. A CPU profile of the deployed Worker during twelve such visits had no hot function: 30% was garbage collection and the rest was spread thin. Over six hours, the whole Worker's CPU was 61 ms at the median and 142 ms at P90. The 945 ms seen once on /bills/mo/2027/hb-85 did not come back. A new isolate starting up is a guess, not a finding.

**No query is slow.** `EXPLAIN ANALYZE` of the page's largest reads on production (versions, cast counts, bill detail, related bills) used index scans and ran in 2 to 31 ms, with planning often as long as the run. Hyperdrive's average query latency was 15 ms. No larger database or paid product is needed.

**The page waits many times in a row.** Two things add up:

1. *Cache lookups.* The page read 13 entries in 5 waves, each wave starting after the last. About a minute after a visit, when the entries were still fresh but only in R2, the same ten bills took 824 to 1888 ms, against about 330 to 450 ms from the regional cache. So the waves cost most of the time even with nothing to read from Postgres. The time of one R2 read was not measured on its own.
2. *Round trips.* On a miss, nearly every query waited for the one before it. On one connection pg sends one query at a time.

## Decision

1. **One entry for the page** (`bundle.ts` beside the page). `bill-page-1` holds every read that depends on the bill alone: the bill, classification, versions, machine text, policy spread, fiscal notes, sign-ins, graph, code sections, section headings and the newest floor vote. A signed-out visit waits on three lookups: the legislature codes, the bill's id, and this entry.
2. **The page's code still asks for each read by name.** `shareInRequest` hands the request the values under the keys their own loaders use, so `sharedRead` returns them with no lookup. They last for that Worker request only. If the entry cannot be read, each part is read on its own as before, so one failing optional read (the vote's seats) still costs only itself.
3. **A miss reads everything on one pipelined connection** (decision 0824). `together` starts independent reads at once and reports a failure only after all have settled, so no query runs on after the rollback. The same readers outside this page (the workspace bill page, text page, panel, vote page) pipeline as well.
4. **Nothing private goes in.** The reader's district, legislators, casts, lists and workspace are read as before, outside the entry. The entry has the bill's purge tag. An event on one of the bill's votes purges the bill's tag too (`tagsForEvents`), so the vote inside it does not outlive a purge.
5. **Decision 0831's connection limits stand.** The shared part of a signed-out visit holds one connection at a time.

## Measured

Before, on production (first signed-out visit, total ms): wa/2025-2026/sb-5436 1934, ma/194th/s-493 1404, ok/2025-2026/hb-4190 1429, in/2025/scr-9 1645, tn/113/hjr-872 1494, ny/2025-2026/a-6597 1407, ca/20252026/sb-626 1885, us/119/hr-11225 1110, il/103rd/hb-23 2313, mi/2023-2024/sb-331 1777.

Main against this change, on the archbox with a proxy adding 15 ms to each database round trip, one bill with text, a floor vote, a hearing and a code change (median of 7). The 100 ms for a cache lookup is an assumption, used to show the effect of the waves:

| Case | Lookups, in waves | Main | This change |
| --- | --- | --- | --- |
| Every entry misses, lookups free | 13 in 5, now 3 in 3 | 988 ms | 269 ms |
| Every entry misses, 100 ms a lookup | same | 1480 ms | 570 ms |
| Every entry hits, 100 ms a lookup | same | 507 ms | 308 ms |

These are simulated. The production "after" times can only be taken once this is deployed.

`test/k935-bill-page-bundle.test.tsx` holds the page to three lookups, one connection and at most 20 round trips on a miss (13 today), the same HTML as the separate reads, and the fallback.

## Consequence

- The page's entry repeats data the separate entries also hold for other pages, so R2 stores some of it twice.
- The entry is as fresh as its oldest part: all of it is read at once and refreshed at once, every 300 seconds, on the bill's purge, or after a change to its shape. Raise the number in `bill-page-1` when a part's shape changes, along with that part's own key.
- A read added to the page that depends on the bill alone belongs in `readBillPage`, under the key its loader uses. Left out, it still works but adds a lookup.
