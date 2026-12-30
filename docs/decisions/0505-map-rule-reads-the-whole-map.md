# 0505 The map's 20-bill rule reads the whole map, and every figure is shaded

## Context

On 2026-12-04 the owner showed the national map with North Dakota (18 bills) and Delaware (10)
left white under "Fewer than 20 bills (not shaded)", while other states with fewer than 20 bills
behind other figures were shaded. The owner asked for every dashboard setting to be correct and
granular. An audit of every layer and overlay on production data found:

- Counts were held back when the bills behind the whole map were under 20. That is why Congress
  Recent activity and Legislative pace were blank (0 of 437 shaded).
- Time to passage, the enactment rate and the bipartisan score kept the rule for each district.
  So Congress Time to passage shaded 0 of 437, the state houses 872 of 4,930, and the enactment
  rate 2,369 of 4,930.
- Pace and the enactment rate used four equal steps up to the largest value. About 99% of state
  house districts fell in one pace step, and 891 of 1,229 state senate districts fell in the
  lightest enactment step.

Decision 0270 had set the per-district rule. The interface rule (AGENTS.md section 8) says a
chart with fewer than 20 bills behind it shows a table instead. The map is the chart.

## Decision

- Every state and district with a figure is shaded, however few bills are behind it. This
  covers counts, rates per seat, shares, medians, scores and the rising topic. A count of 10
  bills is exact, and a median of 2 bills is the true median of those bills. The district panel
  and the table link to the bills behind every figure, so a reader can see how many there are.
- The 20-bill rule reads the bills behind the whole map:
  - For states, the sum of `billsBehind` over the states with a figure (`allUnderMinimum`).
  - For districts, the larger of the maps' and the districts' bills behind the measure
    (`layerUnderMinimum`).
  A map under 20 is left blank, with the table below it standing in. The states map already
  says why in its note.
- A blank state or district has no figure, so the legend and hover text say "No data". The
  "Fewer than 20 bills (not shaded)" legend words are removed.
- Steps:
  - Whole-number figures step by quartiles (`zeroOrQuartileBins`, decision 0489): bills,
    acted on, enacted and median days.
  - Pace and percents step by quantiles of the values shown (`zeroOrQuantileBins`): the
    enactment rate, the bipartisan share and a share of the session's bills. Each cutoff is
    rounded as the legend prints it (`paceSnap`, `percentSnap`), with extra places when rounding
    would merge steps.
  - When a quarter or more of the values are 0, 0 keeps the lightest step.
  - Scores, rates per seat and the shape score are unchanged. The rising topic keeps equal
    steps of its change.
- This supersedes decision 0270's "20-bill rule by district" bullet. The rest of 0270 stands.

## Consequence

On production data, Congress Recent activity and Legislative pace shade all 437 districts, and
the Bills sponsored map shades North Dakota and Delaware. Time to passage, the enactment rate and
the bipartisan score shade every district that has a figure. `test/k449-map-shading.test.ts`
checks the rule and the steps. Two assertions in `test/k163-map-scales.test.tsx` and
`test/dashboards.test.tsx` checked the old per-state rule and were updated in their own commit.

Resolutions: the owner said on 2026-12-04 that resolutions should count, or, better, that the
dashboards should be filterable by bill type. The district figures already count every bill
type. The summary's time to passage leaves resolutions out (decision 0391). A bill-type filter
for the dashboards is its own task (K-453). Until then this change leaves both as they are.
