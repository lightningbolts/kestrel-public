# 0050 Compact storage for bill text: one line map per version, neighbour diffs, lz4

- Date: 2026-11-22
- Task: follows decision 0046 (Congress text and the text backfill)

## Context

Decision 0046 started a text backfill for every stored Washington version, with Congress next.
Before Congress text was queued, the database was measured on production with 128 Washington
versions done (database 748 MB in all):

| Table | Rows | Size | Per version |
| --- | --- | --- | --- |
| `core.bill_version_lines` | 40,302 | 5.05 MB | 39.5 KB (315 lines at about 125 B each) |
| `core.bill_version_sections` | 904 | 1.63 MB (body 2.33 MB raw, 1.23 MB stored with pglz) | 12.7 KB |
| clean text in object storage | 128 | | about 18 KB |

Washington has 1.94 versions per bill on average, 7 at most. The worker diffed every new
version against every other version of the bill, so a bill with n versions stored n(n-1)/2
diffs, and the line table was three times the size of the text it pointed into. At that rate a
full Washington biennium (about 6,800 versions) needs about 270 MB for line rows alone, and a
Congress or a larger state several times that, against the 8 GB disk of the Supabase plan.

## Decision

- **One line map per version.** `core.bill_version_line_maps` holds one row per version with
  four arrays (`pages`, `lines`, `char_starts`, `char_ends`); element i of each array is one
  printed line, in text order. The arrays are fixed-width integers (smallint, smallint,
  integer, integer), so a 315-line version is about 3.8 KB before compression, against 39.5 KB
  as rows. `core.bill_version_lines` becomes a view that unnests the map, so readers
  (`apps/web/lib/data/drafts.ts`, the amendment language) keep the same columns. The migration
  copies existing rows in order and drops the old table.
- **Diffs against neighbours only.** When a version's text arrives, the worker diffs it against
  the version just before and just after it among the bill's versions with text (order:
  `ordinal, version_date, id`, removed versions left out). That is n-1 diffs per bill instead
  of n(n-1)/2, and the step links on the bill page are exactly these pairs.
- **Other pairs on demand.** When a reader picks a pair with no stored diff in the From/To form,
  the bill page queues a `diff_versions` job (priority 3, deduplicated as
  `diff_versions:<from>:<to>` while it waits) in its own short transaction, after the page's
  read-only one, and skips prefetches. The panel says the comparison is being made and to
  reload in a minute. The worker stores the diff with `diff_pair`, which checks that both
  versions belong to one bill and have text, and the diff is kept from then on. Diffs stored
  before this change also stay.
- **lz4 for large values.** The four array columns, `bill_version_sections.body`, and
  `bill_version_diffs.hunks` use lz4 instead of the default pglz. Supabase's Postgres 17 has
  lz4 built in. lz4 compresses a little less than pglz but reads several times faster, and
  these columns are read whole on every bill page.

## Expected size per biennium

Per version, after this change: sections about 12.7 KB, line map about 4 KB, plus about half
a diff (n-1 per bill). Diff size was not measured at scale (5 diffs at the time), so the figures
below leave diffs out; they are the next thing to measure once the backfill finishes.

| Scope | Versions | Before | After |
| --- | --- | --- | --- |
| Washington, one biennium | about 6,800 (3,500 bills at 1.94) | about 355 MB | about 115 MB |
| Congress, one Congress | about 22,000 (17,000 bills at 1.3), if prints are the size of Washington's | about 1.15 GB | about 370 MB |
| All states, one biennium (projection) | about 225,000 (150,000 bills at 1.5) | about 12 GB | about 3.8 GB |

Clean text stays in object storage (R2), not in Postgres, and is not counted here.

## Consequence

- The line map and the on-demand diffs are new code paths. The text tests cover the neighbour
  pairs, an on-demand pair queued twice (one diff, no second fetch), and recovery; the web tests
  write the map directly.
- A pair a reader asks for takes one worker cycle to appear. The worker cron runs every five
  minutes, so the wait can be that long when the queue is busy with the backfill.
- Rows already stored keep pglz until they are rewritten. `alter column ... set compression`
  only affects new values; the lines are rewritten by the migration itself, so they get lz4.
- If a version is removed or a new version is inserted between two others, the new neighbour
  pairs are diffed when the new version's text arrives, but an old pair that is no longer
  adjacent stays stored. That costs a little space and is harmless.
- The size figures for Congress and other states are projections from Washington's measured
  sizes. Measure them again when the Congress text backfill is done.
- The first production deploy of revision 0006 timed out. Production runs migrations with an 8 s
  statement and lock timeout, and the ingest jobs (the Congress re-import committed every 200
  bills, about 17 minutes) kept write transactions open on `core.bill_versions`, whose lock the
  new foreign key needs. The migration rolled back, and the web and worker deploys were skipped.
  The revision now takes its locks up front with a 60 s lock timeout, and the re-import was
  stopped for the deploy and restarted after it.
