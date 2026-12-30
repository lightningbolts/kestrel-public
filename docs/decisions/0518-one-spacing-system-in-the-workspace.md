# 0518 One spacing system in the workspace

- Date: 2026-12-04
- Task: K-465. Builds on decisions 0447 (the redesign foundation), 0453 and 0454 (the workspace area),
  0499 (K-434's defects), 0511 (field rows), and 0514 (flat disclosures).

## Context

On 2026-12-04 the owner found uneven padding across the workspace again:

- **Recently viewed.** The Yours and Team group and the All, Changed, Tracked, Not tracked group were
  stacked with no gap. The second group stretched across the row in equal segments as wide as its
  longest label. Find sat 24 px from its field, and Clear history wrapped under the field, touching it.
  The page wrapped each toolbar line in a `folder-tools-row` that had no CSS.
- **A client with no bills.** The empty line touched the New list form. The form's field, client
  menu, and Create list ran together with no gap, because the form had layout only inside the folder
  tree.
- **Share and Export** sat on the head's last line, under the title, not beside it.

We audited every page under `/w/<ws>/` at 375, 768, and 1,280 px on a seeded local workspace. A
script measured the gaps between controls, empty lines against what follows, text against box
borders, and table edges. We also read the screenshots. The defects above were the only spacing
defects. The vote page's Seat view, Color seats by, and Full roll call groups had the same stretched
segments.

## Decision

1. **One spacing scale.** `--space-1` to `--space-6` (4, 8, 12, 16, 24, 32 px) in `globals.css`. The
   shared row, toolbar, form-row, and empty-state rules use only these steps.
2. **One toolbar pattern.** `.folder-tools` and `.folder-tools-row` put groups 24 px apart in a row
   and rows 16 px apart. A `.folder-tools-row` is always a line of its own, with 32 px under the
   toolbar. At 640 px and below every control takes the full width, as before.
3. **Segmented groups in the workspace fit their labels** above 640 px (`grid-auto-columns: auto`), as
   the public filters' groups do (decision 0511's K-452 sidebar rule). They are never stretched across
   a row. At 640 px and below a group fills its row in equal segments, as the design spec says.
4. **A search keeps its button close.** A toolbar search (`.menu-form[role="search"]`) sets its field
   and Find 8 px apart, as a field row does, and keeps them on one line on a phone, the field taking
   the room left.
5. **One form-row pattern.** `.form-row` (controls.css) is a label over one run of controls 8 px
   apart, wrapping whole controls when the column is narrow. A client's New list uses it. The folder
   tree keeps its stacked New list (session K-463 owns the tree).
6. **One empty-state pattern.** In `.ws-area` an empty line stands 24 px above a form, field row,
   disclosure, button, or toolbar that follows it. A source note under it stays close.
7. **A workspace head's actions are centred on the title block** (`align-items: center`), so Share
   and Export, or a page's menu, line up with the title, not with the meta line under it.

Later on 2026-12-04 the owner reported the dashboard: on a phone it looked broken, and Pipeline over
time had no padding on any width. The first audit had missed both, because the audit workspace had
no dashboard data and was checked in light theme only. With 30 tracked bills and the insights job
run, and in dark theme, we found:

- **The trend chart sat in a filled card with no padding.** `.ws-area .box.pad` gave every padded box
  the raised card, and outranked the rule that keeps a chart flat (decision 0454), while
  `.ws-area .chart.box.pad` took the padding away. The bars, legend, and footer touched the card's
  edge.
- **On a phone**, the bar's Search was a 36 by 44 px oval beside the round bell; a short panel note
  (Pipeline's) sat squeezed to the right of its title, while longer ones wrapped under theirs; and
  the dashboard's tables (Sponsor strength, Pipeline, Stale bills, Daily counts, and on other
  workspaces Recorded votes, Movers, and the states table) were cut off mid-gutter at the right edge,
  their last columns out of sight and a bill's title wrapping one word a line.

8. **A chart never takes the raised card.** The card rule is
   `.ws-area .box.pad:not(.form-box, .chart)`, so a chart stays flat, as on the State board (`.dash`
   already did this). No filled box in the workspace has zero padding.
9. **The bar's Search is a round 44 px target** at 640 px and below, like the bell.
10. **At 640 px and below a panel's note goes under its title**, 4 px below, whatever its length.
11. **At 640 px and below the dashboard's tables stack** with the shared `.stack` pattern (decision
    0039, K-321): each row a block, its title first, then each value under its column name
    (`data-label`). This covers Recorded votes, Sponsor strength, Movers, Pipeline, the states table,
    Stale bills, Daily counts, the bills behind a number, and Saved reports. In the workspace a
    stacked row keeps the flat frame: a rule between rows and the gutter as its edge, with no box
    inset.
12. **A table that still scrolls sideways at phone width scrolls from screen edge to screen edge**
    (the spreadsheet Table view, a list's table, Recently viewed, and the lobbying log), so it is cut
    at the glass, not inside the gutter. Its cells sit 12 px apart, and its first column keeps room
    for a few words a line.

## Consequence

- `apps/web/test/k465-ws-padding.test.tsx` lays out the Recently viewed toolbar, a client's empty
  folder with New list, and a workspace head in headless Chrome with the site's stylesheet. At 375 and
  1,280 px it checks the gaps, that no segment is stretched past its label, and that the actions are
  centred. Its source checks keep the pages on the shared classes and the rules on the scale's tokens.
  Seven of its eight checks fail before this change. Its dashboard checks lay out the bar, the trend
  chart, a stacked Pipeline, and a wide table at 375 and 1,280 px: the chart is flat, no filled box
  has its content on its edge, Search is 44 by 44 px, the note is under the title, nothing needs a
  sideways scroll but the wide table, and that one spans the screen. All four fail before the second
  round.
- The vote page's two seat controls now fit side by side on a desktop.
- Not changed here: the menu rules and the folder tree (K-463), the Gantt (K-467), a bill's action
  timeline and tab row, which scroll sideways by design, and the tables in rule 12.
