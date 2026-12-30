# 0467 A steady map frame, a titled legend, and a two-column panel head

## Context

The owner asked on 2026-12-03 (K-409) for three fixes to the MapLibre maps: a key that is easy to
read, a map frame that keeps its size and place when a state or district is clicked or a view is
switched, and a panel title that never runs under or against the Close button. The dashboards map,
the district map pages, both workspace maps and the vote page's district shapes each drew their
own frame, legend and panel.

## Decision

1. **Shared parts.** `components/map/MapParts.tsx` holds `MapFrame`, `MapLegend` and `MapPanel`.
   Every map draws through them, so they share one frame height, one legend layout and one panel
   head.
2. **One frame height.** `.kmap-frame` keeps `height: clamp(360px, 62vh, 640px)` and adds
   `contain: strict`, so nothing inside it can size it. The panel is a side column (a bottom sheet
   at 640 px and below) inside the frame. A map that cannot be drawn (no tiles, no WebGL, a load
   error) now shows its reason in the middle of a frame of the same height, on `--sunk`, instead of
   a short note. The line under the controls reserves two lines on a desktop, three up to 1100 px
   and five on a phone, so the frame does not move when the view or mode changes its wording.
3. **The legend.** One card, 248 px wide in every mode, in the frame's lower-left corner: a title
   naming what the map shades (the mode's label, with the scale's label such as "Per seat" beside
   it; the district figure's label; the workspace measure; the vote map's color mode), then a
   sequential scale as one bar of the four steps edge to edge, outlined in `--map-line` as the
   shapes are, with tick labels under it at each step's lower edge and at the top. At 640 px and
   below only the two ends and the middle are labeled. Each step's full range ("Over 25 to 50") is
   in the step's tooltip and in a list for screen readers. Category keys (party, vote groups) are
   14 px squares outlined as the shapes are, in one column beside their labels. Every map has a
   swatch for shapes with no figure, marked `data-no-data`: it keeps the map's existing words
   ("Fewer than 20 bills (not shaded)", "0 bills", "Not loaded"), and says "No data" where the map
   had none (the party views, the vote map's unshaded districts).
4. **Never covering the selection.** When a click opens the panel and the clicked point sits under
   the panel or the legend, the map pans the point to the middle of the part of the frame the
   panel leaves clear. An address search flies to that same clear middle.
5. **The panel head.** A grid: the title in a `minmax(0, 1fr)` column that wraps on words
   (`overflow-wrap: break-word`), Close in an `auto` column, 12 px apart, the title's first line
   centered on the button.

## Consequence

- A map that fails after the page opened (no WebGL found, a load error) still drops its controls
  and address search, which the reader cannot use without the map; only the frame's height is kept.
- The legend's step words are no longer printed in the card; the tick labels give the edges, and
  the full range of each step stays in the tooltip and for screen readers (design spec "names each
  bin's range").
- The list of chambers with no score under the map still changes with the view, as the design spec
  places it there.
