# 0527 One map toolbar, a popup clear of the zoom buttons, a time slider, and one map for the workspace

## Context

The owner asked on 2026-12-04 (K-475) for four fixes to the dashboards map. Its control row had
the States and Districts switch low, the Mode and Bill type menus stacked in a second column, the
Count and Per seat switch floating in the middle, and Hide borders and Full screen at yet another
height on the far right. The row kept each view's controls in one shared grid cell, and the Bill
type menu, placed outside the cell, fell into a second grid row. The details panel opened over the
map with odd padding and could reach the zoom buttons. The owner also asked for a start and end
date slider and for the workspace Insights map to match the public one.

## Decision

1. **Three groups, fixed rows.** The control row is a `role="toolbar"` of three groups: what to
   map (the view, the mode or district layer, the bill type), how to measure (Count or Per seat, or
   the chamber; the district figure, its score and range) and the view actions (Hide borders, Full
   screen). Every control is `--control-h` (44 px) tall, the buttons included, and centered on one
   line. The rows are set by the map's own width through a container query, so the workspace map in
   its narrower column lays out the same way: all three groups in one row from 1440 px, what to map
   and the view actions over how to measure from 820 px, and one group to a row below that.
2. **Steady across views.** The two views' controls still share a stacked cell, now one per group,
   so switching views never changes a row and the frame under the toolbar stays put (decision
   0467). The controls that appear only for some choices (the chamber, the score and its range) sit
   at the end of their group, so the room they keep is never between two shown controls. Under
   600 px the groups wrap to several lines and kept room would leave empty lines, so there a hidden
   control takes no space; the line of words under the toolbar keeps its own room as before.
3. **The panel and the zoom buttons.** The map keeps its zoom buttons in the top-left corner.
   The side panel is never wider than the frame less the zoom buttons' column (`--kmap-zoom-x`),
   and the phone sheet never taller than the frame less the buttons' corner (`--kmap-zoom-y`), so the
   panel never covers them at any frame size. `MapParts.panelCover` and `zoomBox` hold the same
   numbers, and a test checks every frame size from 320 to 1600 px wide. The panel takes the
   redesign's panel padding (16 and 24 px, 16 px on a phone), keeps the 14 px radius of the site's
   cards, and centers its title on Close.

4. **A time slider from stored weeks.** The dashboard job writes `ml.dashboard_weeks`: for each
   legislature and bill-type group, one row per Monday-to-Sunday week of the last 104 weeks that had
   any activity, holding the ids of the bills introduced, enacted, and acted on that week and the
   number of actions. The job rewrites a legislature's rows each run, so a run is idempotent. The
   map reads every legislature's weeks once as counts (`GET /dashboards/weeks`, cached five
   minutes, about 30 KB compressed), and the slider's two native range inputs, labeled From and To,
   add up the weeks between them in the browser on every step, with no request and no debounce.
   Moving a handle redraws the shading, the legend, the line of words, and the state panel together.
   Rule 25 holds: no page counts bills when it opens.
5. **What the slider changes.** It applies to the States view's Bill activity (bills introduced),
   Legislative pace (actions a week), and Enactment rate (bills enacted, and the share of the bills
   introduced in the span that were enacted by the last count) modes, by count and per seat. The
   other modes describe a session as a whole or the last seven days, so there the slider is dimmed
   and the map shows the session. Until a handle moves, the map shows the session as before. The
   last date stops at the day the weeks were counted. A range number links to
   `/dashboards/range/<state>`, which lists the stored bill ids of those weeks, so the count and the
   list agree. The 20-bill rule reads the busiest week's acted-on bills for pace, the fewest the span
   can hold, so a chart never stands on fewer than 20 bills.
6. **District maps.** The slider covers the States view. The Districts view and the district map
   pages keep the session's figures; the row keeps its room in the Districts view so a view switch
   still moves nothing.

7. **One engine for every map.** `components/map/engine.ts` holds what every map shares: making
   the map (`createMap`: manifest, MapLibre, PMTiles, zoom buttons, no rotation, cooperative
   gestures, the party hatch), the colors, the theme, full screen, and the hover note's placement.
   The public map and both workspace Insights maps use it, so a workspace map is never a weaker copy.
   The workspace states and district maps now have the public map's toolbar (what to map, view
   actions), Hide borders, Full screen, the hover outline and the note that follows the pointer, and
   the details panel (`MapPanel`, which never covers the zoom buttons) in place of leaving the page
   on a click. Every number in the panel links to its bills.
8. **The workspace slider.** The workspace states map has the same From and To slider. It counts
   the workspace's tracked bills by the day each was introduced: the page reads those days for its
   own tracked bills by primary key in the same transaction (`introducedDays`), a light read, and
   the browser counts them for each span. A span's count links to the state's tracked bills with
   `from` and `to`, which the bills page applies. Moved forward this week has no span, so there the
   slider is dimmed, as it is in the public map's session-wide modes. The workspace district map,
   like the public Districts view, has no slider.

## Consequence

The control row reads as one toolbar at every width, and a view switch moves nothing. The new
toolbar name for screen readers, "Map controls", is plain words and is listed for the copy writer,
as are the slider's lines of words (`COPY.span` in `lib/map/copy.ts`). After the migration, the
dashboard job's next run fills `ml.dashboard_weeks`; until then the slider stays dimmed.
