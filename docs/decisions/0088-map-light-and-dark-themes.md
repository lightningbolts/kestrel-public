# 0088: The dashboards map in light and dark, with contrast checked

## Context

The MapLibre map on `/dashboards` and the per-state district maps (K-27, decision 0082) drew most parts with
MapLibre defaults. The owner found the look unacceptable. Problems:

- The basemap was the same in both themes.
- Adjacent party fills met with no line between them, so a Democratic district next to a Republican one ran
  together at low zoom.
- State borders disappeared under the district fills.
- Selection and hover were a thin line that vanished over a dark fill.
- The zoom buttons, credits, and gesture message were MapLibre's own.
- On a phone, the first view sat below the district tiles' minimum zoom (2), so the Districts view drew no
  districts at all.

The design spec (section on the geographic map) sets the following, but gives no contrast rule for map marks:

- land in a paper color
- water and roads one step darker
- place names in the muted ink
- a dark version for the dark theme
- `--s1` to `--s4` for shading
- `--dem`, `--rep`, and `--ind` for parties

## Decision

- **Tokens.** Every map color is a `--map-*` token in `app/globals.css`, with a light value and a dark value.
  `readColors()` reads the tokens when the map loads and again whenever the theme changes. The party colors and
  `--ink` are the site's own tokens.
- **Basemap.** Both themes come from the same Protomaps tiles:
  - Land is `--map-land`. The background is the water color, because the open sea is where the tiles have no
    land.
  - Only sea and lake polygons are drawn above the shapes, so a district over a bay ends at the shore.
  - The tiles' untyped water polygons are left out, because they are simplified into wedges at middle zooms.
  - State names show as postal abbreviations below zoom 5 and as full names from zoom 5. City names start at
    zoom 5.
- **Contrast.** WCAG AA in both themes, enforced by `apps/web/test/k27-map-theme.test.ts`:
  - Adjacent shaded shapes are parted by a `--map-edge` line (white in light, near-black in dark). The edge is
    3:1 or more against each party fill.
  - Each party fill is 3:1 or more against the land.
  - `--map-line` outlines unshaded shapes and every legend swatch. It is 3:1 or more on land and on
    `--surface`.
  - State borders over a district layer, hover, and selection are each a dark (or light) line on a wider
    `--map-edge` casing, so they read over any fill.
  - Place names are `--map-label` (the muted ink) on a halo, at 4.5:1 or more.
- **Chrome.** The legend, hover note, details panel, loading card, and zoom buttons use the site's surface,
  border, and ink tokens. On a phone:
  - The panel is a sheet over the lower part of the map.
  - The credits move to the top corner, clear of the legend.
- **Minimum zoom.** The map's minimum zoom is 2, the district tiles' minimum, so the Districts view always draws
  districts.

## Consequence

- A new map color must be a `--map-*` token with both theme values, and must keep the test passing.
- Changing a party or surface token also re-checks the map.
- On a phone-width frame the national view is cropped by a few percent at zoom 2. The reader can pan to see the
  rest.
