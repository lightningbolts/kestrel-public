# 0946 The law pages' kept reads are not in R2

- Date: 2026-12-25
- Task: K-1092. Replaces the store that decision 0920 chose for the law pages; its versions, checks and
  shapes stand. Follows decision 0944, which moved the page cache.

## Context

With the page cache out of R2, `kept/` entries still made about 1,700 writes every five minutes: about 14
million a month, or $60. Nearly all were law pages.

From 06:20 on 25 December to 02:00 on 26 December (UTC), `law-base`, `law-linked` and `law-tree` made
273,000 writes. 81% of their lookups found nothing: crawlers open sections nobody has opened before,
and there are about 1.6 million. The lookups that did find an entry were sent 184 MB in all. At R2's
$4.50 for a million writes and Supabase's $0.09 for a GB, those writes cost about $1.23 and spared
about $0.02.

## Decision

1. Each kind of kept read names its home in `HOMES` (`lib/kept.ts`): R2 or Cloudflare's own cache (the
   Cache API), which charges for no read or write. A new kind does not compile without one.
2. Every `law-` kind lives in Cloudflare's cache. Keys, versions, checks and the 30-day limit are as
   before, and an entry still outlives a deploy.
3. Roll calls, dashboards, map districts and topic windows stay in R2: they are few, or heavy to read.
   Roll calls wrote 17,000 times in the same 20 hours, which stays within the free million a month.

## Consequence

- Each data center has its own copy, and Cloudflare may drop one early. The page then reads the
  database. If every law lookup that R2 answered were read from Supabase instead, that would be about
  7 GB a month; the new cache answers part of them.
- The law entries already in R2 are no longer read. They can be deleted by the prefix `kept/law-`.
