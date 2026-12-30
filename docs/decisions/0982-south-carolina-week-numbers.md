# 0982: Read South Carolina's schedule by the week a page names

- **Date:** 2026-12-28
- **Task:** K-1214. Changes decision 0562 for South Carolina.

## Context

South Carolina's meeting schedule is read by `archiveweek`: 0 for this week, 1 for last week, -1 for
next week. Kestrel dropped a page whose heading named another week than the number should. All day every
Monday, and on Saturdays from 4:30 PM, the site counts from the next week, so in the 28 days to December
28, 2026 every Monday run and every late Saturday run failed on some pages. The pages were right; the
number was not. On Monday, December 28, `1` was this week, and Kestrel refused it all day.

So a hearing of the current week that was added, moved or cancelled on a Monday was not seen until
Tuesday. The site also repeats its last posted week for any number past it.

## Decision

1. A live run files a page under the week its heading names, if that is a Monday at most one week from
   the week the number should name. Further off is still an error.
2. When the oldest page is a week ahead, the run reads one page further back, so the week behind is
   still read: 10 page requests in place of 8, on those days only.
3. A missing meeting is cancelled only in a week that both chambers' pages gave in that run, and, as
   before, only when no page failed.
4. The backfill keeps the strict check. It keeps its place by the number, so accepting a shifted page
   could skip a week.

## Consequence

South Carolina's hearings are followed on Mondays and Saturday evenings as on any other day, and its
runs no longer count as failed then. Other days ask for the same pages as before.
