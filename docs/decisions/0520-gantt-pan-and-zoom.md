# 0520. The folder Gantt pans and zooms

## Context

The owner asked for the workspace Timeline's Gantt to be "much more manipulatable", to the standard
of Linear's timeline (K-467): zoom with the wheel, drag, and go past both ends of the dates. Before
this, the chart (decision 0142) was laid out on the server to fit its box or a fixed 2× or 4× width
chosen in the address (`zoom=`), and the box scrolled sideways. The recent months crowded at Fit,
and nothing could show the months ahead of the last mark.

## Decision

- **One world, moved by a transform.** The server still lays out every bar, hearing, vote, cutoff,
  and the Today line, as a percentage of one "world" from the data's first day to its last (future
  cutoffs and scheduled hearings included). The axis and the plot each hold one copy of that world;
  the script (`components/GanttView.tsx`) sets its width to zoom and a `translate3d` to pan. Nothing
  re-renders while the reader drags. The axis ticks are the one part the script draws, and they
  re-render only when their unit changes or the view leaves the stretch already drawn (one view's
  width either side). Time never scrolls natively, so the bill labels and the axis stay put.
- **The rules are pure** (`lib/ganttView.ts`, tested in `test/k467-gantt-view.test.ts`): zoom keeps
  the day under the pointer in place; a day is at most 96 px wide, and the widest view is four
  years or twice the data's span; the data's first day may sit as far right as 90% across and its
  last as far left as 10%, and zoomed in, the right edge may reach 183 days past today.
- **Input.** Ctrl or Cmd with the wheel and a trackpad pinch (Chrome and Firefox send it as a Ctrl
  wheel, Safari as gesture events) zoom around the pointer. A plain vertical wheel scrolls the rows;
  a sideways wheel or Shift with the wheel pans time. Dragging pans, with inertia (speed capped at
  2.5 px/ms) unless the reader asks for reduced motion. Touch: one finger drags (the plot keeps
  `touch-action: pan-y`, so vertical swipes still scroll the rows), two fingers pinch. Keys, with
  the chart focused: arrows pan (Shift for three times as far), + and - zoom, T goes to today, F
  fits.
- **Controls** above the chart: Zoom out and Zoom in, Fit, Today, and a Week / Month / Quarter /
  Year scale showing 28, 122, 365, or 1,096 days; the scale the view is at (within 10%) shows as
  pressed. Fit, Today, and the scales glide over 220 ms, or jump with reduced motion or a hidden
  page. Today puts today two thirds of the way across, as decision 0142 did. The controls hold
  their place but stay hidden until the script runs.
- **Axis.** The unit is chosen by the zoom alone: days, weeks (Mondays), two weeks, months,
  quarters, half years, then years. A unit is used only when its longest label ("Mar 1", "Sep 28",
  "Jan 2026", "2026") fits before the next tick, so labels never overlap. A small label at the left
  edge names the larger period there ("March 2026" over days and weeks, "2026" over months).
- **Hover and click.** A bar, hearing, vote, or cutoff shows a tip with its stage and dates, then
  the bill's latest action. The server's `title` is the tip without scripts; with scripts it moves
  into the tip on first hover, so the browser's own tooltip never doubles it. The row under the
  pointer is shaded across the labels and the plot. A click (under 4 px of movement) on a mark
  opens the bill through its label's link.
- **Remembered.** The view (its left day, its zoom, whether it follows Fit) and the row scroll are
  kept in `sessionStorage` per page path, so each list, client, and all-tracked-bills view keeps its
  own. The live refresh (K-438, `router.refresh`) re-renders the chart in place, so the view stays;
  new data refits only a chart left at Fit.
- **The zoom left the address.** `zoom=` and the toolbar's Fit / 2× / 4× menu are gone; an old link
  with `zoom=` loads normally and ignores it. The density stays in the address.
- **Speed.** Rows are not virtualized in script: each plot row has `content-visibility: auto`, so
  rows out of view skip layout and paint. With 300 bills and 1,625 marks in a development build, a
  zoom step took at most 2.1 ms of script, style, and layout, and a pan step at most 1.4 ms.
- **Motion.** The design spec says motion is CSS only. Inertia and the 220 ms glide are the
  exception the owner asked for here, and both turn off under `prefers-reduced-motion`.
- **Copy.** New words: "Zoom out", "Zoom in", "Week", "Month", "Quarter", "Year", "Scale", "Latest
  action". "Fit" and "Today" already existed.

## Consequence

Without scripts the chart is what the server drew: the whole range at Fit, with titles on every
mark, and the cutoffs listed under it. The chart with fewer than 20 bills is still a table. Colors
and marks are unchanged (positions and party colors are not in the chart). Pinch on a phone needs
both fingers to land on the plot; a vertical swipe that the browser has already taken for scrolling
does not turn into a pinch. The K-98 tests that read the zoom from the address and the month labels
at 2× and 4× now check the new behavior instead.
