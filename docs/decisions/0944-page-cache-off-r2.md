# 0944 The page cache is not in R2

- Date: 2026-12-25
- Task: K-1086. Replaces the storage choice of decision 0035. Decisions 0036 (purge by tag), 0062
  (stale while it refreshes) and 0920 (kept reads) stand.

## Context

Cloudflare's bill for 25 November to 24 December was $143.12; the three before it were $5.53. R2 charges
$4.50 for a million writes. The Next.js data cache made 18.4 million of the 21.4 million writes, about
$81. Of its 20.9 million reads, 87% found nothing: an entry is fresh for five minutes, each deploy
starts the cache empty, and most visits were crawlers opening pages that nobody opened again soon.
Nothing deleted old entries: 14 million objects, 143 GB.

Kept reads (decision 0920) wrote about 0.6 million more on 25 December. Part of that is each entry
written once, but a law page also wrote its whole entry again after each five-minute check that found
no change.

## Decision

1. The data cache lives only in Cloudflare's own cache (the Cache API), through `lib/pageCache.ts`. It
   charges for no read or write. Keys, build ids, and purge by tag are as before.
2. An entry stays up to 24 hours, the longest `lib/cache.ts` serves one. The minute-long copy that stood
   in front of R2 is gone: this is the same cache.
3. Kept reads stay in R2, which is what spares Supabase. The time of a check is noted in Cloudflare's
   cache, not in the object.
4. Cloudflare's own builds are off. They cost $8.47; GitHub Actions makes every real deploy. Two Worker
   settings do it: "Disable builds" stops only the builds of `main`, and "Builds for non-production
   branches" must be off too.

## Consequence

- Each data center has its own copy, where R2 had one for all. The Worker runs beside the database, in
  few data centers, so an entry is read from the database at most a few times instead of once.
- Cloudflare may drop an entry early. The page then reads the database.
- A data center that did not make a check makes its own: one short statement.
- Before a new use of R2, count its writes: a million a day is $135 a month.
