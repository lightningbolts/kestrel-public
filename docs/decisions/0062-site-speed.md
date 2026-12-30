# 0062 Site speed: stale-while-revalidate shared reads, a per-vote party majority, two indexes

- Date: 2026-11-22
- Task: K-52

## Context

On 2026-11-22 the owner said page loads felt slow. Timings from curl against https://kestrel.joinclick.co (time to first byte, from the US west coast; "cold" is a record no one had opened in the last 5 minutes, "warm" the same request again):

| Page | Cold (s) | First view of an entry past 5 min (s) | Warm (s) | HTML |
| --- | --- | --- | --- | --- |
| Home | 0.13 to 0.17 | 0.19 | 0.16 to 0.20 | 35 KB |
| `/bills` | 0.11 to 0.36 | | 0.14 to 0.65 | 231 KB |
| A bill | 0.44 to 0.96 | 0.05 to 1.20 | 0.04 to 0.13 | 227 KB |
| Its `/text` page | 0.54 to 1.11 | | 0.05 to 0.06 | 60 KB |
| `/people` | 0.14 to 0.23 | | 0.15 to 0.92 | 230 KB |
| A person | 1.42 to 3.19 | 0.05 to 0.14 | 0.03 to 0.25 | 89 KB |
| `/dashboards` | 0.13 to 0.21 | 0.24 | 0.15 to 0.22 | 59 KB |
| A vote | 0.41 to 0.58 | 0.13 to 0.64 | 0.06 to 0.23 | 266 KB |
| `/hearings` | 0.13 to 0.68 | 1.02 | 0.14 to 0.18 | 21 KB |

Three runs of 3 records each (`/text` measured after K-48 deployed, when it stopped answering 401). The middle column opened 11 pages, waited 400 seconds, and opened them again: 4 of the 11 paid a full read (0.6 to 1.2 s) on that view. A repeat within a second or two sometimes paid a full read too (a person 1.45 s, a vote 1.69 s), because the new entry is written after the response.

Client-side navigation in the browser: index pages took 105 to 160 ms, a bill page 990 ms, and a person page 1.4 to 1.7 s, with nothing on screen until the page arrived.

Where the time went:

- **Every shared entry older than 5 minutes was read again before the page was sent.** Decision 0035 promised that no reader sees data older than the 5-minute TTL, so `sharedRead` threw away a stale entry and read Postgres in the foreground. Next.js was already refreshing it in the background. Traffic is light, so most visits found entries past 5 minutes and paid the full cold cost; the cache helped mostly on immediate repeats.
- **A member's voting record grouped every party cast in the table.** `core.vote_cast_flags` joined `core.vote_party_majorities`, which groups `core.vote_casts` by vote and party. A filter on a person and a session cannot pass through that join, so each of the record's two reads aggregated about 180,000 party casts from a sequential scan of the 137 MB table: 750 ms to 1.15 s on production with a cold buffer cache (`EXPLAIN ANALYZE`, 2026-11-22), and 80 ms on average when cached (`pg_stat_statements`). This was most of the person page's 1.5 to 3.2 s.
- **The bill page's sponsor list scanned `core.bill_sponsors`.** The only index leading on `bill_id` skips sponsors with no linked person, and the list includes them, so every bill page scanned 155,000 rows (23 ms on average, 58 ms measured, 4,500 calls).
- **The person page awaited independent reads in turn**: the profile, then the voting record, then the reader's session, then their follows, then their alerts.
- **Not the cause:** HTML size. `/people` is 229 KB and a vote page 243 KB, about 60 percent of it the React Server Components payload, but both are sent with Brotli at 18 to 36 KB. The bill page's own reads were already parallel (decision 0058).

## Decision

- **Stale while revalidate.** `sharedRead` (`apps/web/lib/cache.ts`) now serves an entry past its 5-minute TTL as it is, while Next.js reads it again in the background. Next.js 15 hands that read to the Worker's `waitUntil`, so the reader does not wait for it, and the next reader gets the new value.
- **The new rule and its bounds.** This replaces decision 0035's "no reader sees data older than the TTL":
  - An entry is fresh for 5 minutes (`SHARED_TTL`).
  - After that it is served while it refreshes, up to its stale limit: 24 hours (`STALE_TAGGED`) for a read tagged with a bill, a vote, or a person, and 1 hour (`STALE_UNTAGGED`) for any other read (the home page, lists, hearings, dashboards, district maps). An entry older than its limit is read directly, as before.
  - A cached miss (`null`) is never served past 5 minutes, so a record published after someone opened its URL still shows within 5 minutes.
  - An event still purges the bill's, its votes', and its people's entries at once (decision 0036), and a purged entry reads as a miss, so a new action or vote shows within about a minute as before.
  - So a reader sees data older than 5 minutes only when they are the first to open that page since its entry went stale, and only for changes that wrote no event (for example a corrected title, a new committee seat, or a list's order). That reader's visit refreshes the entry. The oldest such view is 1 hour for lists and 24 hours for a record's page.
  - The tagged limit is longer because event purges already keep a record's page current; the untagged limit is shorter because nothing purges a list.
- **Per-vote party majority.** Migration 0008 replaces `core.vote_cast_flags` with the same columns and the same rule, but reads each cast's party majority from that cast's own vote and party through a lateral lookup, so a filter on a person or a session reads only that member's votes. `core.vote_party_majorities` stays for the vote page, which reads it for one vote. A schema test checks the two agree on a majority, a tie, an independent, and a cast with no party.
- **Indexes.** Migration 0008 adds `bill_sponsors_bill` on `core.bill_sponsors (bill_id)` and the partial covering index `vote_casts_party` on `core.vote_casts (vote_id, party_at_vote) include (position) where party_at_vote is not null`, about an eighth of the table. The migration allows a minute for writers' locks, as revision 0006 does.
- **Parallel reads on the person page.** The profile, the voting record, and the reader's session are read at once, then the reader's follows and alerts at once. The reader's own data still goes through `asUser` and never into a shared entry.
- **Unchanged on purpose:**
  - Detail pages (a bill, a person, a vote) still have no `loading.tsx`, so a removed record keeps its 404 (decision 0034).
  - Link prefetching stays at the Next.js default.
  - The `/bills` and `/people` indexes and the dashboards belong to K-49, K-50, and K-51, which change them at the same time.

## Timings

Production deploys only from `main`, so the "after" timings for the pages are taken after this change merges; this section gives what can be measured beforehand.

| Measurement (production, 2026-11-22) | Before | After |
| --- | --- | --- |
| A member's voting-record counts, cold buffers (`EXPLAIN ANALYZE`, 1,256 roll calls) | 750 ms | 177 ms with the lateral lookup and no new index yet |
| The same, a member with 4,626 casts | 1,146 ms | 201 ms, same conditions |
| A bill's sponsor list | 58 ms (sequential scan of 155,000 rows) | an index lookup of a few rows |
| A page whose entry is past 5 minutes | a full read: 0.6 to 1.2 s on 4 of 11 pages | a cache hit: 0.04 to 0.25 s, the warm column |
| Person page reads | profile, then record, then reader, then follows, then alerts | two rounds |

The person page, the slowest cold page at 1.4 to 3.2 s, spent most of its time in the two voting-record reads, which now take about a quarter as long before `vote_casts_party` makes each lookup index-only.

## Consequence

- Most page views now cost a cache hit (40 to 250 ms to the first byte) instead of a full read. Only a URL no one has opened in the last hour (untagged) or day (tagged) pays the cold cost.
- The dispatcher's purge jobs (decision 0036) now matter for freshness, not only speed. A purge job that expires after 10 minutes leaves its entries to the next view's background refresh, so one more reader can see the old value.
- A new shared read that shows a bill, a vote, or a person must still pass the matching tag, or it gets the 24-hour limit with no purge to keep it current.
- **Follow-up:** a detail page shows nothing until it is ready, because it has no skeleton. A navigation indicator that does not stream the page (for example Next.js `useLinkStatus` on links) would give feedback without breaking the 404.
