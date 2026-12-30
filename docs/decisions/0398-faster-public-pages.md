# 0398 Load the heaviest public pages faster

- Date: 2026-11-30
- Task: K-325

## Context

A review on 2026-11-30 checked the heaviest public pages against AGENTS.md rules 24 and 25 and
found reads and bytes that nothing on the page needed:

- `/health` read its MCP call counts one KV key at a time: 12 totals of 8 shards, 96 reads in turn,
  after the adapter table's query finished.
- The member page's `loadPerson` read the member's 15 recent votes and their sources, which only
  the side panel shows. The voting record tallied each page of votes and then read each row's
  party majority from `core.vote_casts` again, a second walk over the same casts.
- The vote page read the vote twice: `voteById` (the head and every cast) for the crumbs and title,
  then `voteHead` for the body. The casts it read were never used.
- `/dashboards` passed every legislature's whole row to the map in the browser, including fields
  the map never reads. Dense tables prefetched every row's link: 50 bills on `/bills`, every member
  and their committees on `/people`, and about ten figure links a row in the legislature table.
- A select's hidden sizer rendered every option (hundreds on the committee filter). The seat chart
  printed 17-digit coordinates and float drift such as `6.123233995736766e-15` into every circle.
  Fonts came from a Google Fonts stylesheet that blocked the first paint (decision 0037 listed it).
- `/dashboards/[scope]` read every legislature's whole panel to fill its legislature menu.

## Decision

1. **`/health`.** `kvUsage().today()` reads all its shard keys with one bulk KV `get` (an array of
   keys, at most 100 a call, the Workers limit), and `freeTotal()` reads its 8 with one. The `KV`
   type gains the array overload, and `memoryKV` implements it with the same limit. The page reads
   the adapter table and the counts at once.
2. **Member page.** `loadPerson` no longer reads recent votes. The side panel reads them through
   `loadPersonVotes(id, jurisdictionId)`, its own shared entry with the person's tag. The voting
   record groups the page's casts once by vote and party: the tally and each row's party majority
   both come from that grouping.
3. **Vote page.** `voteById` is gone. `voteHead` also returns the legislature, the session's name,
   and the bill's full label (`billLabel`, with any Washington prefix, as `voteById` printed it),
   title, and address, so `loadVotePage` reads the vote once. The cache key is unchanged: the old
   entries' `vote` held the same fields and more.
4. **Not done: `chamberTiles` only on the map view.** Decision 0399 (K-326, merged after this
   task's review was written) redraws every vote view in the browser from one cached entry, so the
   map view's tiles must be in it. Leaving them out would bring back the round trip 0399 removed.
   The tiles are read once a cache entry, not on every view.
5. **Dashboards.** `/dashboards` passes `mapStates(states)` (`lib/map/mapStates.ts`) to the map: each
   legislature without its title, kind, session, and count time, and each figure as its id, measure,
   and value, plus the bills behind it for a summary figure, the name for the rising topic, and the
   party for a seat count. The table under the map still renders on the server from the whole rows.
   The `data-figure` attributes, which nothing read, are gone.
6. **Prefetch.** These links set `prefetch={false}`: the bill numbers on `/bills`, the names, bill
   counts, and committees on `/people` (`PersonName` takes the prop), the legislature and district
   map links in the dashboards tables, and every figure link (`Fig`), which only sits in dense grids.
   Other links keep the Next.js default (decision 0062).
7. **Select sizer.** The sizer renders the three longest labels (`sizerLabels`, `lib/selSizer.ts`)
   instead of every option. It keeps three, not one, because a label with more letters is not
   always wider in a proportional font.
8. **Seat chart.** Each seat's coordinates, radius, and stroke are rounded once to 0.01 SVG units
   (`svgUnits`), a tenth of a pixel or less at any size the chart is drawn.
9. **Fonts.** The root layout loads DM Sans, Source Serif 4 (both with the optical size axis), and
   JetBrains Mono 600 through `next/font/google`. They are the same families and weights, fetched at
   build time and served from the site, with metric-matched fallbacks. Only the Latin files are
   preloaded. `--sans`, `--serif`, and `--mono` read the `--font-*` variables. The build now needs to
   reach Google Fonts; a page view never does.
10. **MapLibre CSS** was already imported only by the four map components, so Next.js puts it only
    on routes that draw a map. Nothing changed.
11. **Images.** The only image is a member's official photo: one external URL with no `srcset`, so
    `sizes` has nothing to choose. It gets its drawn `width` and `height` (96 by 120) and
    `decoding="async"` instead.
12. **`/dashboards/[scope]`** reads `legislatureNames` under the shared key `["legislature-names"]`:
    abbreviation, name, and kind only, from the stored `ml.dashboard_national` row (rule 25), else
    the same live function as `legislatures()`.

## Measurements

A local production build (`opennextjs-cloudflare build`) of `origin/main` (04416ee9) and of this
branch, each served by `wrangler dev` (workerd) against a local database seeded with 52 legislatures,
6,240 members, 20,800 bills, and 1,040 roll calls with 62,400 casts, plus a stored national row.
Production data is larger, and production has a real round trip to Postgres, so these local numbers
understate both the saved reads and the saved bytes. Times are time to first byte in ms. "Warm" is
a shared-cache hit, the median of 20 interleaved requests. "Cold" is the first request after a
restart with an empty cache, the median of 10 rounds, with the order alternating.

| Page | Cold before | Cold after | Warm before | Warm after | HTML before | HTML after | Brotli before | Brotli after |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `/` | 300 | 300 | 11.2 | 11.6 | 37,105 | 37,391 | 6,232 | 6,265 |
| `/dashboards` | 43 | 43 | 16.1 | 15.8 | 149,972 | 146,861 | 10,255 | 10,068 |
| `/dashboards/wa` | 31 | 32 | 10.5 | 10.6 | 30,615 | 28,904 | 5,572 | 5,417 |
| `/bills` | 83 | 79 | 20.0 | 20.0 | 171,644 | 169,353 | 9,461 | 9,114 |
| `/people/<id>` | 51 | 49 | 13.6 | 13.0 | 70,437 | 70,681 | 7,711 | 7,707 |
| A vote page | 42.5 | 41.8 | 11.2 | 11.1 | 107,159 | 104,629 | 12,013 | 11,607 |
| `/health` | 46 | 26 | 33.8 | 13.4 | 24,013 | 24,257 | 4,900 | 4,916 |

- The warm columns come from the run with this branch on the port `origin/main` used first. The
  first run, with the servers the other way round, gave this branch 1 to 2 ms more on `/dashboards`
  and `/bills`. Swapping the ports moved that gap to the other build, so it belongs to the server
  slot, not the code.
- The vote page's cold row warms the route on another vote first, so it compares the cache miss.
  Read as the very first request to the route in a new isolate, it was 3 ms slower after (53 and 56
  ms), which is the route's code loading, not its reads. The reads alone, timed on one connection
  200 times: `voteById` plus `publicVotePage` 9.5 ms before, `publicVotePage` 7.5 ms after.
- The small HTML gains on `/`, `/people/<id>`, and `/health` are the three font preload links that
  replace the Google Fonts stylesheet, which itself was a blocking request to another host.
- The map's props: on a fixture of 56 legislatures as full as production's
  (`test/k325-faster-pages.test.tsx`), 233,187 bytes of JSON for the whole rows and 164,489 for
  `mapStates`. The test's budget is 175,000.

## Consequence

- A new field the map reads must be added to `mapStates`, or the map sees it as missing. The
  type (`MapLegislature`) makes the map's code fail to compile until it is.
- A new dense table of links should set `prefetch={false}` on its row links.
- Two tests that asserted every option in a select's sizer (`stable-layout`, `menus-no-js`) now
  assert the longest labels, and `k76-type-mobile` checks the bar's figure link instead of the
  removed `data-figure` attribute.
