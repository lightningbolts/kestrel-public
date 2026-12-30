# 0900 A readable lobbying panel on the bill page, and Back returns to the reader's place

- Date: 2026-12-23
- Task: K-1029. Builds on decisions 0844 (the panel), 0873 (the bill's Lobbying section), 0656 (keep
  the place on a full load), 0528 and 0201 (skeletons and their cross-fade), 0068 (held height).

## Context

The owner: the panel under the bill page's connections map "should be formatted better", and
"clicking on lobby links and going back doesn't go back to the previous position on the page, and
it's sudden loading going back". Each organization was one run-on line, the heading sat against the
map's key, and the notes ran together.

Measured on a production build at 1,440 px (test/k1029-back-browser.test.ts, before this change),
every return case failed. The router restores the bill page from its cache in one commit, but the
three sections that fetch after mount (this panel, the Lobbying section, Rules) came back empty: the
first frame was 4,212 px tall instead of 7,919, so the browser clamped a reader at 6,644 to 3,400,
and the rows then popped in. Cases: the Back link and the browser's Back from the panel (sections
asked for again, blank first frame), Back from low in the Lobbying section (6,644 → 3,400), after
62 s on the organization (same), with slow answers (same), after a full load of the organization
page (same), from a record off the site (same), from the connections explorer (1,553 → 2,269), at
375 px (9,612 → 4,056), and the workspace bill page. Within a few seconds near the top of a page
the browser's own restore was right, which is why a quick check on the live site passed.

## Decision

1. **The panel is tables.** Organizations that lobbied on it: Organization, Reports, Latest, Filed
   by (the record's link), with Position only where a state's reports state one. Organizations that
   signed in: Organization, Position (navy Support, amber Oppose, as WhoSignedIn), and the people
   who supported, opposed, or took no position. Rules keep a list. On a phone the site's stacked
   rows. Each group's heading line has its count ("5 of 45") and one link to every row: the page's
   own Lobbying, Who signed in or Rules section where the page has it, so the same list is not
   repeated from the explorer; else the explorer. The five here are ranked by reports (the section below is
   newest first), so the table stays as the summary and the section is the whole list. A trailing
   `*` on a filer's name is dropped in display only, here and in the Lobbying section. The no-position sentence, each note, the
   explorer link, and the as-of line each have their own line. The panel has a section's space
   above it.
2. **The panel holds its space while it loads.** The bill's detail read now also returns enough of
   how many organizations lobbied on it, signed in, and rulemakings follow from it (item 7; inside
   the same statement, so still three lookups, decision 0836). While the panel loads, a skeleton of
   that many rows holds its place and cross-fades into it (decision 0528); a bill with none draws
   nothing and takes no space.
3. **The tab remembers after-mount answers** (`lib/tabMemory.ts`). The panel, the Lobbying section
   (each page of it) and Rules read through it. A kept answer is drawn in the component's first
   render, so Back paints the page whole, and no request is made while it is fresh (60 s, the
   router's own `staleTimes.dynamic`); after that it stays on screen while a new one is asked for.
   Memory only, per tab, at most 24 answers, keyed by the request's address, never on the server.
   Only public reads are kept, and the panel keeps only what it draws (no workspace overlay).
   Pagers and filters are unchanged: the Lobbying pager keeps its pages, versions and held height
   as decision 0873 says.
4. **The place is restored once, before paint** (`components/BackLink.tsx`). The reader's position
   is noted per address as they scroll, read when Back or Forward starts, and set in the layout
   effect of the commit that shows the page, if the reader has not scrolled, tapped, or pressed a
   key. Never later, never twice.
5. **A Back that reloads the page holds the sections' heights** (`lib/heldHeights.ts`, `lib/useHeld.ts`).
   A full-load return has no memory. Each of the three sections notes its drawn height (to the
   hundredth of a pixel), per address and window width, in sessionStorage (numbers only, 30 addresses). A `<head>`
   script, on a Back or Forward load only, gives each its old height before the body is parsed, so
   the browser restores the place against a page of the right height. Each lets go of it in the
   layout effect of the render that draws its rows.

### After the review (2026-12-23)

6. **Places per history entry.** The reader's place is kept per history entry (the Navigation
   API's entry key; the address where a browser lacks it), at most 50, so one bill open twice at two
   depths keeps both. A Back that changes only the fragment restores nothing (the browser moves to
   the fragment), and a pending restore expires on its own after 5 s.
7. **Counts with a bound.** The bill read returns lobbying's stored count (`lobby_bill_summaries`)
   and, for sign-ins and rulemakings, the distinct count of at most 25 index entries, capped at 7:
   enough for the skeleton to know whether the panel will draw "5 of 6" or only its link. The panel names a total only where it is exact without an
   unbounded count: the stored lobbying count, or a group whose every row the read returned. Else
   the link says "See all in Who signed in" with no number.
8. **Rules link to the page's Rules section**, since the explorer draws six rulemakings at most.
9. **Positions in full.** A lobbying row shows every position the reports state ("supporting and
   opposing, earlier monitoring"), not only the newest. A sign-in's label comes from its people's
   counts: Support or Oppose (navy, amber) only when all took that side, Both when some supported
   and some opposed, Mixed when one side and the rest took no position, Other when none took a side.
10. **One box for skeleton and rows**, so the rows take the skeleton's place in the same parent and
    the shared reveal cross-fades them (decision 0528).
11. **The Lobbying section on Back** seeds its version check from a restored page (a newer list
    behind a stale one is still said), and keeps its rows' held height and the filings the reader
    opened per history entry, set again before paint. It drops PDC's trailing `*` as the panel does.
12. **Wording** as approved by the owner (listed in the K-1029 copy file).

### After CI (2026-12-24)

13. **The skeleton is the panel.** It draws the panel's own headings, count and link lines, tables
    and notes, with placeholder rows and its words hidden under the shared shimmer. Every cell is
    one line, ending in an ellipsis with the whole name in its title, so a row's height never
    depends on its words, and the rows replace the skeleton with no move at 1,440 or 375 px (it was
    48 px). Grid items may shrink to the column: one-line cells had pushed a phone page to 682 px.
14. **A section with nothing adds no box.** No empty placeholder sits among the page's bands. The
    panel's skeleton, drawn whenever the page's counts say rows will come, is what a reloaded Back
    holds; Rules draws a held skeleton section only when the page's count says rulemakings exist,
    and otherwise nothing, as before K-1029.
15. **The filer travels on the lobbying edge**, so the proof keeps its shape (`{label, href}`).

## Consequence

- Every return case in the test lands within 2 px at the first painted frame and never moves; a
  page still in memory shows no skeleton or blank section and asks nothing.
- A new section that loads after mount should read through `useRemembered` and carry `useHeld`, or
  Back will clamp again.
- An answer can be up to 60 s old when drawn on Back; the Lobbying section's own version check still
  catches a list that changed while paging.
