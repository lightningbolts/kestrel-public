# 0485 Highlight a committee on the people page's seat chart in place

- Date: 2026-12-03
- Task: K-427

## Context

On 2026-12-03 the owner reported that switching "Highlight committee" on the people page's seat
chart (`/people?chart=us`, House) took 2 to 3 seconds. The rule is at most 1 s for every
interaction, with 0.5 s preferred. Measured on production in a browser: Agriculture 2.6 s,
Appropriations 3.4 s, Budget 2.8 s, Education 3.9 s, Ethics 3.3 s, Financial Services 2.8 s. Each
pick was a full RSC navigation of `/people` (230 to 350 KB decoded). The first byte came in about
0.11 s and then the response streamed for 2.7 to 3.8 s. The same address fetched with curl (`RSC: 1`
and a new `_rsc`) finished in 0.36 to 0.55 s.

In the code, the picker was a GET `<Form>` with `submitOnChange`, so every choice rendered the whole
page again on the server. The chart's data came from `loadMakeup(abbr, side, committee)`, a shared
read keyed `["makeup", abbr, side, committee]`. The list's entry is keyed by its whole query, and
that query includes the committee when the chart's menu is the list's own `committee` filter.

### Why the browser was slower than curl

The router headers do not cause it. On a local production build (`next build` and `next start`,
Postgres 17 on the same machine) with a seeded sample, an RSC request for
`/people?chart=us&committee=<id>` took the same time with the headers the browser sent
(`Next-Router-State-Tree`, `Next-Url`) as without them, for both a cold and a warm entry:

| Request | Cold entries | Warm entries |
| --- | --- | --- |
| With the browser's router headers | 119 to 129 ms | 14 to 21 ms |
| `RSC: 1` only | 118 to 128 ms | 14 to 16 ms |

The difference is whether the shared cache already has the entries. Every committee was part of
two cache keys (the chart and the list), so the first pick of each committee read both from the
database. That is about 15 sequential statements through Hyperdrive, counted locally with each
read's transaction statements. The chart read the chamber, head, committees, seats, tiles and map
key. The list read the committee, count, rows, member committees and sources. On top of these come
two cache writes. The owner's curl requests came after the browser had opened the same addresses, so they found warm
entries. We could not read production for this task, so the production split between database
round trips and cache writes is not measured. The local numbers above show that the headers make
no difference and that cold entries cost about 8 times as much as warm ones.

The seeded sample (`kestrel_k427_perf`, local only): Congress (435 House seats, 6 delegates, 100
senators) and 50 legislatures of 100 and 40 seats, each with three past sessions of ended roles.
The U.S. House has 20 committees of 50 and 100 subcommittees of 15, the Senate 20 and 70, and each
state chamber 15 committees of 12, all with members in every session. It also has 300,000 ingest
runs and a member activity row for every role.

## Decision

- **The chart draws the highlight itself.** `chamberMakeup(..., { inPlace: true })` also reads every
  committee's members this session in one statement (`committeeMembers`) and sends them as
  `memberships`: for each committee, its seats as indexes into the seat list, with its chairs marked
  the same way (`CommitteeSeats`, decision 0412's shape). The same option leaves out the district
  tiles and map key, which the people page's chart never drew. `MakeupChart` takes a `highlight`
  prop (the address key, the committees, the memberships, the server's pick, and the GET form's
  action and hidden inputs). It draws the committee menu, the dimmed and ringed seats
  (`highlightSeats` in `lib/seats.ts`), and the "N of M members highlighted" line with its
  committee link, all from those props.
- **A pick redraws in place.** The chart shows a pick at once. The address follows with
  `replaceQuery` (`history.replaceState(null, ...)`, decision 0399), so it stays a working link. The
  chart reads the highlight from the live address (`committeeFromAddress`), as it reads the color,
  so Back, Forward and a reload show the highlight the address names. A pick holds until the
  address names it. Meanwhile the address may still show the address the pick started from or an
  earlier pick, and the chart ignores both. Any other address (Back, Forward, a link) decides again.
- **The list follows without blocking the chart.** When the menu is the list's own `committee`
  filter, the pick drops `page` from the address and calls
  `router.replace(<address>, { scroll: false })` inside `startTransition`, after the chart has
  redrawn. The router marks a pending navigation as discarded when a new one starts, so with two
  quick picks the second pick's list is the one that lands. A color switch while the list is on its
  way also counts as a navigation in the router's queue (`replaceState` dispatches a restore), so
  the chart asks for the list again at the current address. With the chart's own `hl`, the page
  makes no request at all.
- **One makeup entry per chamber.** `loadMakeup(abbr, side)` is keyed `["makeup-2", abbr, side]`,
  with no committee in the key. The page picks the highlight from that entry (`makeupPick`, which
  keeps only one of the chamber's committees). Any committee choice, by the menu or by the list's
  filter, draws from an entry that is already warm. The page also starts the chart's read beside
  the list's read (`preloadMakeup`) instead of after it. The chart's legislature and chamber come
  from the address and the cached legislature list, and React's `cache` lets the page's own call
  share that read. Only a committee in the other chamber, with no `makeup` key, waits for the
  list's read to set the side.
- **Scripts off is unchanged.** The menu is still a native select named `committee` or `hl` in a GET
  form to `/people`. The form keeps the same hidden inputs and its `<noscript>` Show button
  (decision 0067). The menu no longer submits the form on a choice, because with scripts on it
  redraws in place.
- **The list's filters keep the chart's `hl`.** `PeopleFilters`' live keys are now `color` and `hl`,
  so a filter change after an in-place `hl` pick keeps that pick and does not restore the server's.

### Measurements

| Measure | Before | After |
| --- | --- | --- |
| Local browser, menu pick to the new "N of M" line (headless Chrome, local production build, U.S. House) | 144 to 170 ms (a full RSC navigation) | 5 to 30 ms, with no request for the chart |
| Requests to `/people` per pick, chart's own `hl` | 1 | 0 |
| Requests to `/people` per pick, list's `committee` | 1, which the chart waited for | 1, in a transition after the chart redrew (28 to 46 ms locally) |
| Server, RSC of `/people?chart=us&committee=<id>`, new committee (cold) | 118 to 129 ms | 30 to 40 ms |
| Server, the same, warm | 14 to 21 ms | 9 to 10 ms |
| Statements on a new committee | about 15 (chart 8, list 7) | about 7 (the list only; the chart entry is warm) |
| Full server render in the test (`test/k427-highlight-in-place.test.tsx`, 435 seats, 20 committees) | n/a | 65 to 74 ms, under the 1 s bound |
| In-place redraw in the test renderer, 435 seats | n/a | under the test's 100 ms bound (the test logs the median) |
| RSC response size, U.S. House sample, the same six committees | 339 to 357 KB | 351 to 363 KB |

The added payload is `memberships`, sent once with the chart. For the sample U.S. House (120
committees and subcommittees, 2,500 committee seats) it is 17,854 bytes of JSON, against 178,135
bytes for the 435 seats themselves. The test's House (20 committees of 50) adds 5,174 bytes. The
same six committees' RSC responses grew by 6 to 16 KB, which is about the size of `memberships`.

## Consequence

- A highlight on the people page costs no server round trip for the chart. With the list's committee
  filter, the list still needs a server render, but the chart does not wait for it, and its makeup
  entry is warm.
- The makeup entry holds every committee's seats, so it is a little larger than one committee's
  highlight. The page sends those seats to the browser once.
- `chamberMakeup` without `inPlace` is unchanged for the committee page and the workspace chamber
  page.
- Follow-up: the workspace chamber page (`app/w/[ws]/chambers/[id]/page.tsx`) does not use
  `MakeupChart`, so its highlight is still a GET form that renders the page again. Moving it to
  `MakeupChart`'s `highlight` is its own task.
- Follow-up: the list's pager and its empty-state links ("Clear filters", "Search former members
  too") keep only `color` from the live address (`keep={["color"]}`, which the K-87 source test
  counts). After an in-place `hl` pick, those links still carry the `hl` the server drew until the
  next server render. Adding `hl` to their live keys needs that test's count to change, so it was
  left out of this task. The list's filters already keep it.
- Follow-up: the 435 seats are about 178 KB of the RSC response, and every list request with the
  list's committee filter sends them again. A shorter seat shape (dropping the null vote fields on
  makeup seats) would shrink both.
