# 0307 District count maps step by quartiles

- Date: 2026-11-28
- Task: K-225. Follows decision 0180 (normalized dashboard figures).

## Context

`shadeDistricts` shaded the whole-number district measures (bills sponsored, bills acted on in the last seven days, bills enacted, median days to first-chamber passage) in four equal steps from 0 to the largest value (`modeBins`). A few districts whose members sponsor many bills set the top of the scale, and most districts fell in the lightest step: the same problem decision 0180 fixed for legislator scores.

## Decision

These measures use `quartileBins`: up to four whole-number steps that each hold about a quarter of the districts shown, merged when two cutoffs meet, spread over the dark end of the scale. When every district shown is 0, the map keeps one step holding 0. Shares (the enactment rate) and actions a week keep equal steps, and the shape score keeps its range steps.

## Consequence

- The district count maps show differences among ordinary districts instead of one color.
- A step's width varies; the legend prints each step's edges, as it does for score quartiles.
