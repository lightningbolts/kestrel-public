# 0951 Supabase's outgoing data stays under the plan's limit

- Date: 2026-12-26
- Task: K-1132. Adds to decisions 0687 (read efficiency), 0917, 0920 and 0942.

## Context

The Pro plan includes 250 GB of outgoing data a month, about 8 GB a day. From 10 to 26 December the
database sent 320 GB, about 19.5 GB a day. Measured on 26 December:

- The website read about 6 GB a day in ordinary hours, and 4 GB in one two-hour burst. Nearly every law,
  rule, bill and vote page was drawn for AI crawlers, most of all Exa's, Anthropic's, Meta's and
  ElevenLabs'. Each uses hundreds of addresses, so the limit per address never applied, and Cloudflare
  verifies most of them, so the visit check (decision 0942) lets them through.
- Jobs read about 7 GB a day: the related-bills rechecks 2.4, feeds that start every few minutes and
  load a cursor of up to 736 KB each time, the latency report 0.3 to 1, the map scores 0.3.

## Decision

1. An AI crawler may have ten pages a minute drawn for it, counted by its name across all its
   addresses. Past that it gets a 429 with `Retry-After`. A page already in the edge cache is not counted,
   and a prefetch gets an empty answer. `robots.txt` states the same pace. A turn is noted
   in Cloudflare's cache every six seconds, because the rate limit binding counts per machine and let 56 a
   minute through (K-1160). The count is kept per Cloudflare location, so a crawler that arrives through several gets ten in each.
2. Search engines (Google, Bing), link previews, and pages an assistant opens for a person are not
   slowed.
3. A recheck of a bill's related bills compares and writes in one statement, and only two counts come
   back. The prior-session rows, which follow from the stored matches, are derived when one changed.
4. The latency report's counts and percentiles are computed in the database.
5. A map's bill and vote ids stay in a temporary table there.
6. The worker keeps a copy of each feed's cursor. The database compares checksums and sends the cursor
   only when they differ. A missing or damaged copy costs one full read.

## Consequence

- Expected rows and pages per run (decision 0687): a recheck returns 3 rows, not about 80; the report
  about 55, not about 45,000; a cursor load 1, almost always empty. Pages read in the database are as
  before.
- AI search tools learn of new and changed pages more slowly.
- A new job that reloads its state on every start should compare it in the database, or keep a checked
  copy the way `pipeline/cursor_copy.py` does.
