# 0484 Keep map legend numbers apart and list each panel's sources

- Date: 2026-12-03
- Task: K-426
- Builds on: decision 0467 (the map legend, K-409), 0462 (source lists, K-404), 0413 (the Census
  only on residents-per-seat lines), 0266 (the session on a panel's line), 0153, 0114, and 0483
  (K-425's panel times, unchanged here)

## Context

Production, 2026-12-03 (deploy of 3adb0a25): the `/dashboards` map, "Bill activity, Per seat",
read `2.11  9.55  20.80  28.90149.08` under its scale bar. Each tick label sat centered on its
step edge (`scaleTicks`, `components/map/MapParts.tsx`), so a wide top value or two close inner
labels always touched; "28.90" and "149.08" overlapped by 2 px. Two decimals on a per-seat rate
add width a reader does not need under a bar; the exact edges are in each step's tooltip and the
screen-reader list.

Every dashboard panel's source line (`PanelSource`, `components/Dashboard.tsx`) ran its sources
together in one paragraph joined by semicolons, while the home page already lists one source a
line (`SourceList`, K-404).

## Decision

Legend ticks (every map that draws `MapLegend`: the dashboards map's states and districts, and
both workspace maps):

- A tick label that is a plain decimal ("28.90", "9.55%", "1.25×") is rounded to whole numbers at
  10 and above and one decimal below. A label never gains places, a count or other text stays as
  written, and a share never rounds to 0% or 100% when it is neither (as `formatPercent`).
- Two neighboring ticks with different values that would read the same each keep one more place,
  up to their full labels ("149" and "149" become "148.9" and "149.1").
- The first label is flush with the bar's left end and the last with its right end (unchanged
  CSS). Every label's width is estimated as its character count times 8 px (a tabular digit of
  `--text-small`, 13.5 px, rounded up) on the 222 px bar (the legend's fixed 248 px less padding
  and border). An inner label that would come within 6 px of the label kept before it or of the
  last label is left off. The screen-reader list and each step's tooltip keep every step's full
  range. The legend is 248 px on every screen the site renders, the 375 px phone included, so one
  width covers both.

Panel sources:

- One source: one line, as before: the session, "As of <time>, from <source>.", "Counted <time>."
- Two or more: the same line cites the newest source, and the rest follow under it, newest first,
  through the home page's `SourceList` (one source a line, the same classes, "Show all N sources"
  past three). The line keeps `data-source`, the session name and the "Counted" time.

## Consequence

- Ticks read `2.1  9.6  21  29  149` on the production legend, with room between each.
- A panel with several sources shows one short line and a list; tests that read the panel's
  markup treat the list like the line (`apps/web/test/dashboards.test.tsx`,
  `apps/web/test/k378-dashboards.test.tsx`).
- Times are computed as K-425 left them; only how they are laid out changed.
