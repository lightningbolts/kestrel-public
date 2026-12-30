# 0289 The home page reads its national lists from one precomputed row

- Date: 2026-11-28
- Task: K-205
- Follows: decisions 0153 and 0278

## Context

The home page read its week of bill actions, its newest floor roll calls, and the count of every floor roll call live, across every legislature, whenever its shared cache entry needed a refresh (decision 0153). On 2026-11-28 the production database (Supabase Micro) was disk-starved, and the week of actions (`recentActionsNational`) was the web app's most frequent statement timeout: 44 in one hour. The home page answered 500 for hours while /legislators and /dashboards, which read precomputed rows, still loaded. AGENTS.md rule 25 says no page runs a heavy query when a user opens it.

## Decision

- `ml.home_national()` computes the three lists with the same SQL as `recentActionsNational`, `recentFloorVotesNational` and `floorVoteCountNational`, and its defaults (12 actions, 2 a legislature, 6 votes) are the home page's.
- The hourly dashboards job (`kestrel_ml.dashboards`) writes it into the one-row table `ml.dashboard_home` after the national table's row, in a transaction of its own, so a timeout there keeps the last good row.
- The home page reads that row. It reads the lists live only when there is no row, or the row is more than 6 hours old (the job has stopped).
- The hearings open to testimony and the newest feed read stay live: both are short, indexed reads, and the hearings must start from the moment the page is read.

## Consequence

- The home page's heavy reads run once an hour in the job, not while a reader waits.
- The week of actions and the floor votes can be up to about an hour old, plus the shared cache's 5 minutes. Each row still shows its source's own as-of time.
- A change to the home page's counts or to the TypeScript queries must change `ml.home_national()` in a migration too.
