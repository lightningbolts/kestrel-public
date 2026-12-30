# 0626. Public page defaults and the featured vote

## Context

The UI/UX audit of 2026-12-06 found that several national pages quietly chose Washington for a
reader who had not chosen a state, that the home hero's bill count disagreed with `/bills` and
`/law` because it counts current sessions without saying so, and that the home page never grew the
design spec's featured-vote band. The same pass found that `/find` and `/reps` were two pages for
one task, that `/people` put a Washington seat chart above the national directory, that `/civic`
showed Washington's tools and a future session's deadlines, and that `/compare`, the plans, `/law`,
the dashboards table, and search each left a dead end or a spec pattern in place.

## Decision

- **The hero says what it counts.** The home page's figure is the sum of each loaded legislature's
  current-session bills, the same figure as the dashboards summary, so the headline reads
  "… bills this session in … legislatures" and the number still links to `/dashboards`.
- **The featured vote reads indexes, not a scan.** `lib/data/featuredVote.ts` takes the newest
  floor roll calls per chamber through `votes_floor_roll_calls`, reads each candidate's tally and
  party break through `vote_casts_vote` and `vote_cast_flags`, and chooses the newest in the last
  14 days with a margin of 10 or fewer or a party break, else the newest floor roll call. Only the
  chosen vote's casts are read for its party table and seat arc. The same file caps the home's
  recent-vote list at two per legislature.
- **One task, one address.** `/reps` keeps the address form and the "How the lookup works"
  section at `#how-it-works`; `/find` permanently redirects there with its query. The privacy line
  under every address field is one sentence and a link.
- **The reader's state first.** `/people` lists the directory before its makeup chart and opens
  the chart on the state in the district cookie, else Congress. `/civic` shows the cookie's
  legislature when there is one, otherwise a picker and no tools. Its deadlines use the dashboard
  panel's current session.
- **Law is in the Menu.** The public Menu carries Law at every width; the footer link and the
  code breadcrumb use the same word. The Law hub's four kinds are sentence-case sections with up
  to three unboxed figures.
- **Five columns first.** The dashboards table shows Legislature, Bills, Enacted, Acted on last 7
  days, and Session; a `?columns=more` link shows the rest, so the toggle works without scripts.
- **Search ranks titles first.** Bill results whose title contains the words come before entries
  that matched only their subject text, then the latest action orders them. Empty result groups
  draw no heading.

## Consequence

A national page never pretends the reader lives in Washington; the home page's number matches what
the rest of the site counts; the featured vote is one bounded read with a visible fallback; and
`/find` links keep working through a permanent redirect. The audit's remaining `/votes` default is
left to its own task, and the featured band reads only public, precomputed, or indexed rows.
