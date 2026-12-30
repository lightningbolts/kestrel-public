# 0035 Shared public reads in an R2 data cache, and the seven-item public navigation

- Date: 2026-11-21
- Task: K-29

## Context

- Technical spec section 17 (Caching) says public pages are cached at Cloudflare for 5 minutes, and the dispatcher purges a bill's, vote's, and person's URLs when it writes an event for them.
- Decision 0009 left every public page uncached, because the bill, hearings, reps, and civic pages read the district cookie, and a shared page cache would show one reader's legislators to the next.
- Decision 0034 found that the OpenNext build had no incremental cache configured, so `revalidate` and `unstable_cache` did not persist on Workers.
- Design spec section 9 listed five public navigation items, while the site has seven. The two extra pages, the dashboards (technical spec section 7) and the civic tools (section 17), are required by the higher-ranked technical spec.

## Decision

- **Cache shared data, not pages.** Public pages stay dynamic and still read the district cookie per request. `lib/cache.ts` exports `sharedRead(key, read)`, which runs a cookie-free public read on `withPublic` and keeps its result in the Next.js data cache (`unstable_cache`) for `SHARED_TTL` (300 seconds). This keeps the readers' legislators out of every cache without splitting pages into cookie and shared parts.
- **What is shared:**
  - the home page's panels
  - the dashboards index, each dashboard, each district map, and each figure page
  - the bill page, except the reader's own legislators, which come from the cookie and are read fresh
  - the vote, committee, and person pages
  - The bill list and the hearings week are not shared: their inputs vary widely, and they are cheap keyset reads.
- **Never cached:** anything read through `asUser` with a user, anything in `app`, and anything that depends on a cookie. Hyperdrive query caching stays off (decision 0031).
- **Storage.** OpenNext's R2 incremental cache in the bucket `kestrel-next-cache` (binding `NEXT_INC_CACHE_R2_BUCKET`), behind each colo's Cache API in `short-lived` mode. A repeat read within a minute skips R2.
- **Encoding.** `unstable_cache` stores JSON. `sharedRead` encodes Dates so they come back as Dates, and it refuses a Map, a Set, a bigint, or a function rather than let JSON change it silently. Outside a Next.js request (tests, scripts), it reads directly through the same encoding, so the tests check every cached shape.
- **Entries never outlive their 5 minutes.** (Replaced by decision 0062: a stale entry is now served while it refreshes, up to 1 hour, or 24 hours for a tagged read.) Next.js serves an entry past its `revalidate` age once more while it refreshes in the background, however old it is. Each entry stores the time it was read, and `sharedRead` reads again directly when an entry is older than its ttl. A purged tag already reads as a miss in OpenNext.
- **One key part.** Next.js joins key parts with commas, so `sharedRead` JSON-encodes the whole key into one part, and URL segments containing commas cannot collide with another record's entry.
- **Misses are cached too.** A missing bill or vote is cached as `null` for 5 minutes. A record published after someone opened its URL can take up to 5 minutes to appear there. Not caching misses would let a record removed after caching keep its stale page, because a failed refresh keeps the old entry.
- **Navigation.** Design spec section 9 now lists the seven items the site shows: Home, Your legislators, Bills, Hearings, Dashboards, Civic tools, For organizations.

## Consequence

- Shared reads skip Postgres for 5 minutes, so a new action or vote can take up to about 6 minutes to show on a bill or vote page (5 minutes in R2 plus up to 1 minute in the colo cache). This meets the 5-minute cache in technical spec section 17. It does not yet meet that section's purge-on-event rule, which promises that a new vote shows within a minute.
  - **Follow-up, done:** decision 0036 adds the D1 tag cache, tags each shared read by bill, vote, and person, and has the dispatcher send signed purge requests when it writes an event.
- An unknown URL writes one R2 object for its `null`. The public rate limit (120 requests a minute per address) bounds the write cost.
- The bucket was created on the production Cloudflare account on 2026-11-21. Deploys need the binding in `wrangler.jsonc`, which this task adds.
- New public pages should read shared data through `sharedRead` and keep anything per-reader outside it.
