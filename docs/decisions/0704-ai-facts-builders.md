# 0704: Facts builders for people, committees, votes, dashboards, trends and district maps

## Context

K-725 (decision 0702) added the subject registry, the fenced `<facts>` prompt, storage, and the
`subject=` routes, with the facts builder interface in `apps/web/lib/ai/subjects/facts.ts` and no
real builder. K-726 builds the six public kinds: person, committee, vote, dashboard, trend, and
district map. A builder runs only on a generate miss and on the on-device input route, never when
a page renders (rule 25; decision 0687). `ws_insights` is K-729.

A builder must read what the subject's page already reads, through the same helpers and on
`withPublic` (the route wraps it), so no workspace row can reach a public answer. The only new SQL
is where no page helper does the job without reading far more than the answer needs: one trend
window and one map or district.

## Decision

- **One builder a kind.** `apps/web/lib/ai/subjects/facts/<kind>.ts` exports a `FactsBuilder`, and
  `facts.ts` registers the six in its `BUILDERS` table. `setFactsBuilder` still replaces any of
  them, so the K-725 route tests keep their stubs. Every builder returns the subject's label, the
  facts text and list, and the newest as-of time behind them.
- **Reads.**
  - Person: `memberById`, `committeesFor`, `countSponsoredBills`, `sponsoredBills` (40 newest),
    `voteRecord` with the `broke` filter for the newest session's figures and roll calls,
    `latestRead`, and one private read of `ml.member_party_unity` with the newest
    `ml.member_session_votes.computed_at` and each unity row's `core.chambers` name. Only the
    newest session's unity is printed, one line per chamber. Never `scoresFor`,
    `ml.legislator_scores`, or `ml.topic_trends`.
  - Committee: `committeeById`, `upcomingHearings` (14 days) and `pastHearings`, with
    `pastHearingCount` for the exact past count, and `chamberMakeup`. A leader is listed once, in
    the members loop.
  - Vote: `publicVotePage`, whose seats give each party's Aye and Nay, each member's break with the
    party majority, the changed sides, and the split districts. The party, against-party, changed,
    and split lines are written only for `roll_call` records: a committee report's signatures and a
    voice vote's unnamed members are never counted as votes (rule 9).
  - Dashboard: `dashboard(scope, type)`, its panels' `facts` and `computed_at`, and its figures.
    A part names one panel. A figure whose `chamber_id` is set names the chamber ("Chamber makeup,
    Senate - ..."). The `national` scope reads the one-row `ml.dashboard_national` payload by its
    primary key instead; a part of it does not exist.
  - Trend: one private read of `ml.dashboard_weeks` on the primary key
    `(scope, bill_type, week)` with `week between $3 and $4`, at most 104 rows, plus one indexed
    jurisdictions read so an unknown abbreviation is null rather than an empty trend. Both ends
    must be Mondays. `weekSeries` is not called: it reads every legislature. The acted-on total
    is not summed across weeks (`acted_count` is distinct within one week only); the block states
    the busiest week and links that one week's list.
  - District map: one read of `ml.district_maps` by key and, for one district, one
    `ml.district_shapes` row by `(map_key, district_id)`. A whole map reads its own districts
    (at most 203, Pennsylvania's House) and names one list up to twice the ten-district size, then
    the highest and lowest ten.
- **Caps.** About 6,000 characters a block (`util.assemble`), each quoted title or description at
  most 160 characters, 40 sponsored bills (after the voting record and unity), 12 committees, 6
  vote sessions, 10 party breaks, 40 committee members, 10 upcoming hearings, 25 agenda bill
  titles, 10 past hearings, 10 broke/changed/split names, 8 figures a panel and 48 a dashboard, 5
  week moves, and the district list. A list cut by the cap leaves the rest out of both the text and
  the fact list, so the panel never links a number the model did not see.
- **Links.** Every fact line carries the Kestrel page behind it: a bill, roll call, person,
  committee, hearing, figure, dashboard, range, or district map. A week-over-week move links the
  one week it names. A fact line with no page of its own links its subject's page. National facts
  link `/dashboards` and each figure's own page.
- **Empty sources.** Each builder says "not recorded" (or "none recorded") and never guesses. A
  dashboard with no panels, a map with no districts, a committee with no members, a person with no
  votes, a trend with no weeks, and a national row with no legislatures each have a pinned text.
- **Cost.** The new statements are index reads: the person unity statement is two primary-key
  lookups plus the chambers primary key on each unity row; the trend scope is one
  `jurisdictions_abbr` lookup and the weeks one primary-key range (at most 104 rows); the map is
  one primary-key row and the shapes one primary-key prefix (at most one map's districts); the
  national dashboard is one primary-key read of the one-row `ml.dashboard_national`. The other
  builders send the page helpers' own statements (5 to 11 statements) and read the same panels,
  members, seats, and bills the page shows.

## Consequence

- K-727 can mount the panel on every public subject without a new server read when the page renders;
  facts are built on every generate request, hit or miss, never on page render. K-728 can mount the
  national dashboards panel with
  `dashboard:national`, which reads the stored national row rather than answering 404.
- A trend over 104 weeks reads at most 104 rows, not every legislature's series. A whole district
  map reads one chamber's districts, not a national layer.
- The facts text is deterministic from stored records, so its SHA-256 names the answer. Prose copy
  for the panel is K-727's; these builders write no user-facing copy.
