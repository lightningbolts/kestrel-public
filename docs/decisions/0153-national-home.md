# 0153 The home page is national

- Date: 2026-11-26
- Task: none (owner request)

## Context

Design spec section 9 made the home page Washington's: "Washington State Legislature, 2027
session", "This week in Olympia", Washington's hearings and floor votes, and the other states on a
tile map. That fit v1, when Washington was the only state loaded. Kestrel now loads most state
legislatures and Congress, and the owner asked for the home page to start at the national view and
cover all of them. The owner also asked for loading that matches the page, and for panels of one
width: the old page put the hero and a 380 px "This week" column side by side above full-width
panels.

Production has about 3.5 million bill actions and 385,000 votes. Neither table has an index on the
date alone, so "the newest actions anywhere" or "the newest votes anywhere" as one sorted query
would read the whole table.

## Decision

- **The home page covers every loaded legislature and Congress.** It no longer reads
  `HOME_STATE`. The eyebrow names how many state legislatures are loaded and Congress, and the
  lede's bill count is the sum of each legislature's summary figure (`legislatures()`, the
  `/dashboards` read), linked to `/dashboards`.
- **Bill actions this week** list each moved bill's newest action in the last 7 days by its own
  legislature's date, at most 2 bills from each legislature and 12 rows in all, newest first, so one
  busy chamber does not fill the list. `recentActionsNational` ranks the stored actions by their
  own date, not by `core.bills.last_action_on`, which moves only when the daily restage runs
  (decision 0108), so a scheduled action counts from the start of its day. It takes about 1 second
  on production with a cold cache (read only), behind the shared cache.
- **Hearings** are `/hearings`' 7 days across every legislature, open to testimony.
- **Floor votes** take the newest few per chamber through `votes_chamber_date` and merge them
  (`recentFloorVotesNational`). The total under the table counts every floor roll call; no page
  lists every legislature's floor votes, so that line has no link.
- **A floor roll call stored with official totals and no named casts** shows those totals, as its
  vote page does, not 0 to 0.
- **Each list has a Legislature column** with the state's name, or "Congress".
- **The tile map shows every loaded legislature**, Washington included, under "Legislatures".
- **An empty panel's source line** cites the newest live read of any legislature's bill feed
  (`latestReadNational`; `ingest.runs` is small).
- **One width.** Below the hero, every panel is the page's full width. The hero's headline and lede
  keep an 820 px reading measure.
- **The skeleton has the page's shape.** Decision 0068 still holds: the page arrives whole, with
  no streaming. A scripted click to `/` now shows `HomeSkeleton` (the hero, then one full-width block
  per panel, in order) instead of the generic list skeleton, so nothing moves sideways when the
  page arrives.

Neon wrote the new words: the eyebrow, the lede and its fallback, "Bill actions this week", "No
bill actions recorded in the last 7 days.", "Legislature", "Legislatures", "Legislatures with bills
loaded", "No legislatures have bills loaded yet.", "Showing {shown} of {total} floor votes.", and
"Recent floor votes across legislatures".

## Consequence

- The home read makes three cross-legislature queries, the week's actions, the floor votes merge,
  and the floor vote count, at about 1 second each with a cold cache on production. Both sit behind the shared
  5-minute cache with stale-while-revalidate (decision 0062), so a reader rarely waits on them.
- `/votes`, `/hearings`, `/people`, and `/civic` still fall back to `HOME_STATE` (Washington) when
  no state is chosen. Making them national is the owner's call.
