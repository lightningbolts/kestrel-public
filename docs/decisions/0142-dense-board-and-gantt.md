# 0142. A dense board and Gantt, and readable timelines

## Context

The K-87 user test (docs/reviews/2026-11-25-ui-ux-user-test.md) found that a long list is hard to
take in on the board and the Gantt. With 60 bills the board was about 3,600 px tall and wider than a
laptop screen, because each of nine stage columns had a fixed width, empty stages took a column, and
each card took four lines. The Gantt was an SVG scaled to the page, so its labels drew at about 9 px
and it ran 1,500 px tall with no axis in view. The bill timeline printed stage names on top of one
another when stages changed on close dates, and actions on one day sat on one spot. The design spec
says what each view shows, not how dense it is.

## Decision

- **Density.** The board and the Gantt have two densities, Comfortable and Compact, in the address
  (`density=`). A folder with 30 bills or more opens Compact unless the reader chose. A compact card
  is two lines: bill number and last action date, then the title cut to one line (the full title on
  hover) and the position. The owner shows only in Comfortable. The table view has no density.
- **Board.** A stage column takes width in proportion to its cards (an inline `flex-grow` computed
  from the count), and its cards flow into as many side-by-side runs as that width holds. Stages with
  no bills are named in one line above the board, not given a column. Vetoed and dead still appear
  only when a bill is in them (decision 0006). Column heads stay in view while the page scrolls. At
  phone width the columns stack.
- **Gantt.** The chart is HTML, not SVG, so its text keeps the type scale. It sits in a box no taller
  than the window, with the month axis pinned at the top and the bill labels pinned at the left. A
  zoom of Fit, 2×, or 4× (`zoom=`) widens the track; a zoomed chart opens with Today two thirds of
  the way across. The zoom shows only when the chart is drawn (20 bills or more, the K-87 rule). Each
  bar, vote, and hearing has a title, and each row says its phases in words for screen readers.
  Month labels step so that at most 8 show at Fit, with the year on the first label and on January.
- **Bill timeline.** HTML lanes as before (origin, second chamber, governor or president). Actions
  on one day in one lane are one dot with their count, and its title lists each action. Stage names
  stack into up to three rows by an estimate of their width on the narrowest track (520 px), and the
  track never draws narrower than that; at phone width the chart scrolls inside its box. A month axis
  runs under the lanes.
- **History.** The bill history (public and workspace bill pages share one component) prints a
  day's date once, on its first row, with a stronger rule above each new day. The day's other rows
  carry the date for screen readers only. The first 10 rows show; the rest fold as before.
- **Copy.** The new words are placeholders until Neon reviews them: "No bills in", "Comfortable",
  "Compact", "Density", "Zoom", "Fit", "2×", "4×", "Bill", and "Today".

## Consequence

A 60-bill list measured at 1440 × 900 drops from 3,615 px to 934 px on the compact board with no
sideways scroll, and the Gantt from 1,540 px to 827 px with its text at full size. Nothing scrolls the
page sideways at 375 px. Colors are unchanged: positions keep navy and amber through the shared
position text, so K-88's graded positions (decision 0141) change the board without touching this
layout. The K-87 Gantt tests now check the HTML marks instead of SVG elements.
