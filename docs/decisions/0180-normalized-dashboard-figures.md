# 0180 Normalized dashboard figures: seat bars, rates, and score ranges

- Date: 2026-11-27
- Task: K-163. Builds on decisions 0082 (the MapLibre map), 0126 (map modes on the client), and
  0083 (HTML bar charts).

## Context

The owner reviewed the live dashboards on 2026-11-26. Three figures were hard to take in:

1. "Seats by party in each chamber" was a list of numbers in a closed `<details>`.
2. The national map shaded raw counts, so the largest legislatures led every count mode. New York
   and New Jersey introduce many more bills than Vermont mostly because they are bigger.
3. On Districts, the Legislator score map was "basically all like dark blue". In production
   (2026-11-27) party unity has a median of 97.5% and a minimum of 1.7%. The old scale had four
   equal steps from the smallest value to the largest, so one outlier put about 95% of districts in
   the darkest step. Missed votes had the opposite problem: steps from 0 to the largest value
   (100%) put about 95% of districts in the lightest step.

## Decision

1. **Seats by party is a stacked horizontal bar** (`components/SeatBar.tsx`) in party colors, with
   a 2 px ink mark at half the seats filled. Under the bar, each party's count and share of the
   seats filled are links to its members. The bar is `aria-hidden`; the line under it and the
   tables around it carry every number for a screen reader. The bar replaces the national seats
   table's number list (the table is now open by default), the per-state Chamber makeup panel's SVG
   bar (its table gains a Share column), the map's state panel, and the district map page's seat
   line. Party colors still mean party only.
2. **Count / rate switch on the national map.** Four modes get a segmented switch, and each opens
   on its rate:

   | Mode | Count | Rate | Rate is |
   | --- | --- | --- | --- |
   | Bill activity | Bills introduced | Per seat | Bills introduced ÷ seats filled in every chamber |
   | Recent activity | Bills acted on, last 7 days | Per seat | Bills acted on ÷ seats filled in every chamber |
   | Legislative pace | Actions a week | Per seat | Actions a week ÷ seats filled in every chamber |
   | Enactment rate | Bills enacted | Share | The stored enactment rate |

   Recent activity is per seat, not a share of the session's bills: the summary job counts bills
   acted on across the whole legislature, while the session's bills are one session's, so a
   share could pass 100% when a special session is the current one (PR review).

   "Seats filled" is the sum of the makeup panel's seat counts. A legislature with a chamber whose
   roster is not loaded has no per-seat figure and stays unshaded. The rate is a division of two
   precomputed figures in the page, not a query (AGENTS.md rule 25). The 20-bill rule counts the
   bills behind the count for a count or a per-seat figure, and the session's bills for a share, as
   the enactment rate already did. A per-seat figure reads the roster too, so a legislature whose
   roster is past its freshness target leaves the bins and is marked Not current, as one whose
   bill source is behind already was. Per-seat figures shade by quantile steps (a few legislatures
   still lead by far); shares shade in four equal steps from 0. The other modes are already rates,
   medians, or seats and keep no switch.
3. **Absolute / Relative steps for a legislator score.** Absolute is four fixed steps of 0 to 100%,
   the same on every map. Relative is four steps that each hold about a quarter of the districts
   shown, starting at the lowest score. With nothing chosen, a score opens Relative when 75% or more
   of its shaded districts would fall in one Absolute step (`CROWDED_SHARE`), and Absolute
   otherwise. In production that opens party unity and missed votes Relative and bipartisan
   sponsorship Absolute. The legend names each step's real range and adds the lowest and highest
   score shaded. The bills and shape overlays keep their scales.
4. **The address keeps the choice.** `scale=count|rate` and `range=absolute|relative` join the map's
   query keys (`MAP_KEYS`). A default leaves its key out, so existing links are unchanged. A
   district map page now writes its overlay, score, and range into its address too, and its
   chamber links keep them.
5. **Legend cutoffs snap to what the legend prints** (`percentSnap`, `perSeatSnap`), as decision
   D-05 of the 2026-11-25 UI test did for range steps, so "Over 97%" holds for every district in
   that step. When that precision would merge distinct cutoffs or round one outside the values
   shown (scores of 97.1% to 97.4%), the cutoffs keep up to three more places and the legend
   prints them with as many.

## Consequence

- Most count modes now open on a different picture than before: the legislature that leads is the
  busiest for its size. "Count" brings back the old view.
- A relative map compares districts with each other, not with a fixed standard. Its words under the
  map and its legend say so, and the Absolute switch is one click away.
- Tests: `apps/web/test/k163-map-scales.test.tsx`. The older count tests in
  `test/dashboards.test.tsx` and `test/ui-test-copy.test.tsx` now name the count scale, and each
  gained the share case beside it.
- The new words under the map and in the legend are by Neon (Gemini), applied verbatim.
