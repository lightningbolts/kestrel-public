# 0450 The bill list and bill pages in the redesign's look

- Date: 2026-12-02
- Task: K-379. Builds on decision 0447; revises the bill page's section order (design spec section 9)
  and the eyebrow's bill number face (decision 0394) on the bill and text pages only.

## Context

K-377 (decision 0447) restyled the shared parts. The Bills and Bill boards give the bill list and the
bill page their own layout: the list's search across the top, its filters in a folding column on the
left; the bill page's number in mono above the title, a lede, a stage track under the head, Votes on a
white band, and History and Text beside a narrow aside with the sponsors. The boards show fewer panels
than the bill page has today (no summaries, fiscal note, weigh-in, or comment panel), and the notes
require every panel and control to stay.

## Decision

1. **Unboxed pages.** Inside the area's pages (`.bill-area`: the list, bill, text, and compare
   pages) a `.box` loses its frame and fill, tables lose their outer box and take a rule above each
   row, and folded lists open from a plain link. The diff's change cards keep their frames: a change
   needs its edges to be read.
2. **Source lines in the section head.** Each section the page itself draws (What it does, Where it
   stands, How your legislators voted, Votes, History, Bill text) puts its source line beside its
   heading, as the board does. Panels drawn by shared components (summaries, fiscal notes, related
   bills, the vote panel, the weigh-in box) keep their source line under the panel, as
   `test/k331-bill-page-consistency` requires.
3. **Order.** Every panel stays. The page runs: the head and track; What it does, Plain-English
   summary, Where it stands, Detailed summary, Where this policy spread, and How your legislators
   voted, beside How to weigh in and Have your say; the Votes band; then History, Bill text, and
   Fiscal note, beside Sponsors and Related bills. Votes move ahead of History and Text, and Sponsors
   sit beside History, as on the board.
4. **The stage track** is the stage bar drawn large: the same steps, names, and filled count (eight
   steps, six in a one-chamber legislature), each with the day the bill reached it from the stage
   changes the page already reads, and "Not yet" (the board's words) on the next step while the bill
   can move. Its label is the stage bar's, "Stage: <name>, n of m steps". A vetoed or dead bill marks
   no step as current, and Where it stands keeps the stage bar so its end is named. No query is added.
5. **The lede** is the first sentence of the board's lede, "Introduced <Month D, YYYY> by <prime
   sponsor>.", from the bill's introduced day and first prime sponsor, left out when either is
   missing. The board's second sentence paraphrases the last action, which the app cannot write from
   data; Where it stands keeps the last action's own words.
6. **The bill number in mono** above the title on the bill and text pages, as both boards draw it
   (decision 0394 had it in the body face).
7. **Bill list columns.** The search row and the folding Filters column sit in the page grid through
   a subgrid, so the list stays outside the filter form (a Track button's form never nests in it).
   The two columns start at 1,121 px, where the header also folds (decision 0447); below that the
   filters sit above the list, since the list keeps its columns only down to 821 px. The fold is open
   when the page loads at every width; on a phone the reader folds it with one tap, with no script.
8. **Pips** are the board's short rounded bars, reached ones navy and the rest the pale step, on every
   page that draws the stage bar. The stage name always stands beside them, so the pale step needs no
   3 to 1 contrast of its own (decision 0447, consequence on pale steps).
9. **The band** paints out to the window's edges with a spread shadow clipped to its own height, so a
   section inside the page frame becomes a full-width band without moving out of the frame.

## Consequence

- The board's arc seat charts, threshold line, "Other votes on this bill" table, and the links under
  them belong to the shared vote panel, which this task does not own; the bill page shows today's vote
  panel on the band.
- The board's Copy link button, separate Sponsor and Cosponsors lists, Committee panel, and
  "Your representative" aside are not built: the app has no copy control, lists sponsors in one panel
  with their roles, and asks for the address under How your legislators voted.
