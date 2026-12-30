# 0472 Menus open from the left, bands clip nothing, Nay seats use the pale tokens

## Context

A Neon review (2026-12-03, K-414) reported three layout faults. Each one reproduced in a local
render of the site's stylesheet (before and after screenshots at 375 and 1440 px are listed in
the K-414 pull request):

1. `.pick-menu` set `right: 0`, so it opened leftward from its button. The one override,
   `.row > .pick:first-child .pick-menu`, never matched `FollowButton` (its `PickButton` sits in
   `span.follow-wrap`) or the workspace bill page's `TrackButton` (in `div.mb-3`). A Follow
   button at the left of a narrow window opened its menu past the window's left edge. At the same
   time `placeMenu()` (lib/menuPlacement.ts) assumed a menu opens from `left: 0` and set
   `data-end` to flip it right-aligned, which `.pick-menu` had no rule for.
2. The full-width white bands (`.pp-band`, `.bill-band`, `.vote-band`, `.ac-band`, every other
   `.dash-bands` section) drew their color out to the window edges with
   `box-shadow: 0 0 0 100vmax` and `clip-path: inset(0 -100vmax)`. The clip path also cut every
   menu that opened past the band's top or bottom ("Chart legislature" on `/people`), and
   `clipBand()` only looked at `overflow`, so it did not even shorten the menu to fit.
3. `lib/seats.ts` drew a Nay seat in "party and vote" as
   `color-mix(in srgb, var(--<party>) 26%, var(--surface))`. In dark mode that is 1.58 to 1.62:1
   on `--bg`; the calibrated `--dem-pale`, `--rep-pale` and `--ind-pale` tokens (design spec
   section 1) are 3.41 to 3.62:1.

## Decision

1. `.pick-menu` opens from its button's left edge (`left: 0`), like `.sel ul`.
   `.pick-menu[data-end]` lines it up with the button's right edge (`left: auto; right: 0`). The
   `.row > .pick:first-child` override is gone. `placeMenu()` is unchanged in what it decides,
   and gains one step: when a menu fits on neither side of a narrow button (a phone, a button
   mid-row), `menuShift()` slides it back inside the window with the CSS `translate` property,
   which leaves the open animation's `transform` alone. A menu in the flow (`.scroll-x`) is never
   shifted.
2. A band draws its color with
   `border-image: linear-gradient(var(--raised) 0 0) fill 0 / 0 / 0 100vmax`: one flat color,
   drawn out 100vmax to the left and right only. A border image outside the border box is ink
   overflow, so it widens nothing and the page never scrolls sideways (checked at 375 and 1440
   px), and with no clip path nothing a band holds is cut. The `linear-gradient()` here is the
   CSS way to name a flat color as an image: both stops are the same token, so it is not a
   decorative gradient (AGENTS.md section 8).
3. `clipBand()` also treats an ancestor with a `clip-path` as a boundary, so a clip path added
   later shortens a menu to fit instead of cutting it.
4. A Nay seat's pale party color is `var(--<party>-pale)`. The vote map (`lib/map/voteShading.ts`,
   `components/DistrictMap.tsx`, `components/map/VoteShapeMap.tsx`) takes its fills from
   `groupOf()` and resolves any CSS color, so it follows with no change of its own.

## Consequence

Tests that pinned the old band drawing (K-379, K-380, K-381, K-384) now pin the border image.
`apps/web/test/k414-menus-dark-seats.test.ts` checks the menu rules, `placeMenu()` and
`menuShift()` with fake rects, that no band rule has a clip path, `clipBand()` with a clip path,
and the pale tokens.
