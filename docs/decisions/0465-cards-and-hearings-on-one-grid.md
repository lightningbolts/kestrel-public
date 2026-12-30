# 0465 The legislator cards and the hearings rows on one grid

- Date: 2026-12-03
- Task: K-407. Builds on decisions 0447, 0451 and 0452; no meaning they fix changes.

## Context

The owner (2026-12-03) found the cards on "Your legislators" out of line: in a row of three, the
Committees and Recent votes headings and the buttons sat at different heights, because names,
titles and committee lists differ in length, and the buttons wrapped to different widths. The
hearings page drew each day as its own auto-layout table, so the committee and agenda columns
moved from day to day; the agenda link ran straight after "No agenda published yet."; the bill
titles started wherever each bill number ended; and on a phone the testimony button sat at the
right on one row and the left on another.

## Decision

1. **Cards share the grid's rows.** Each card is four children in a fixed order: the head (role,
   name, party, district and tenure), Committees, Recent votes, and the actions. `.reps3 >
   article.rep-card` spans four rows of the three-column grid and takes them as
   `grid-template-rows: subgrid`, so every card in a row has one height and each of its four parts
   starts on one line across the row. The empty notes ("None recorded.") keep the row too.
2. **One button column.** The actions are full-width buttons, one under the other, in the order
   Follow, Email (or Official contact form), Call the office, Official website; the website link
   is now a button like the rest. The actions row is top-aligned, so the Follow buttons share one
   line across a row and a card with fewer buttons ends with space under its last one rather than
   moving its first. A long label wraps inside its button. The design spec's card has no photo,
   so none is added (the spec wins over the brief's list).
3. **Hearings rows on one grid.** The table and its body are blocks and every row is a CSS grid
   on `--hearing-cols`: an 8rem time column, the committee (2fr), the agenda (3fr) and an 11rem
   column for Sign up to testify, dropped when the legislature has no sign-up link on file.
   Cells keep their table roles for screen readers, and the cells align on the first line's
   baseline. From 641 to 900 px the time keeps a 5.5rem column and the other cells stack beside
   it; at 640 px and below the time is the row's first line and everything else runs full width
   under it, left-aligned.
4. **The agenda** is a grid whose bill numbers take a column as wide as the longest, shared by
   its items through subgrid, so every title starts on one edge; an agenda with no numbers is one
   column. The kind ("Public hearing") does not break across lines. "No agenda published yet."
   and "Official agenda" are each their own line.
5. **Spacing on the scale.** Rows 24 px top and bottom (16 px at 900 px and below), the first day
   heading 24 px under the page head and the next ones 40 px under the last row, 16 px under each
   day heading, 40 px above the source line and pager. The day heading's rule moved from the bare
   `.day` class to `.hearing-day .day` beside the other hearings rules in `app/styles/votes.css`.

## Consequence

- No query, route, label or copy changes. The `.scroll-x` wrapper around each day's table is gone:
  nothing on the page is wider than the column any more.
- The card markup is only used on `/reps`; `/people` and committee pages import only its helpers,
  and the `/reps` skeleton's cards (plain `div`s) are untouched by the subgrid rule.
