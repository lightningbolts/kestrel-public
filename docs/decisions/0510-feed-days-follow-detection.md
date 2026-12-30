# 0510 Feed day headings follow the feed's order

- Date: 2026-12-04
- Task: K-452

## Context

The workspace's Activity view and the Followed legislators feed read events newest detection first (`detected_at`, keyset paged; decisions 0034 and 0495). Both drew their day headings from the legislative date (`occurred_on`) instead. When Kestrel read old actions late, for example votes of April 2025 first detected on December 2, 2026, those rows came first in the feed and drew their own headings, so the page read "Wed Apr 30 2025, Tue Apr 8 2025, Wed Apr 2 2025", then "Sun Nov 22 2026" (owner's screenshot). A day could also appear twice, because the groups were keyed by date but filled in detection order. Rows without a legislative date used the UTC day of detection.

Ordering by the legislative date instead was considered and set aside:

- The new-since-you-looked items (`detected_at` after the user's floor, decision 0040) would scatter through the feed instead of sitting together at the top, under the bar that counts them.
- The Followed legislators feed walks the partial index `bill_events_people (detected_at)` and stops at a page (decision 0495). An order on `occurred_on` would read every matching event of every followed person, or need a new index on a table partitioned by `detected_at`, and a future-dated action would pin itself to the top.

## Decision

- The heading is the day the event was detected, in Kestrel's default time zone (`DEFAULT_TIME_ZONE`), the same key the rows are ordered by. `lib/feedDays.ts` cuts the rows, already in feed order, into runs of one day, so the headings run newest first and no day appears twice. Both feeds use it.
- A row whose legislature acted on another day than its heading shows that date in the row (`components/ActedOn.tsx`), so a heading never claims a date the action does not have.
- The queries and their order do not change.

## Consequence

- A late-read old action sits under the day Kestrel found it, with its own date beside it, and is still marked new.
- `test/k452-feed-order.test.tsx` fails if a feed groups by the legislative date again.
