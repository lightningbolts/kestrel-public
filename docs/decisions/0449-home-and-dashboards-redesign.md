# 0449 The home page and the dashboards on the approved boards

- Date: 2026-12-02
- Task: K-378. Builds on decision 0447 (the shared look). Keeps decisions 0125 (the home tile map),
  0153 (the national home), 0061 and 0082 (the dashboards and their MapLibre map), and 0263 (seat
  facts); every route, query, panel, control, link, and meaning they fix stays.

## Context

The owner approved the Main (home) and State (a legislature's dashboard, Ohio as the example)
boards. The boards were drawn from production data, so some of what they show is not on today's
pages, and some of today's pages (the dashboards index, the district maps, the figure pages, and
the executive orders pages) have no board. The task rules: the same data and queries, no new
figure or control, Neon's words applied exactly, and every number linked to the bills behind it.

## Decision

1. **Home.** The headline and the lede are the board's, filled from what the page already reads:
   "{bills} bills in {n} legislatures" (the count links to the dashboards, as the old lede's
   count did) and "Bills, votes, and legislators in {places}.", where the places are the coverage
   line's words without its count ("50 states, D.C., Puerto Rico, and Congress" when every
   legislature is loaded, else "12 state legislatures and Congress"). With no bills loaded, the
   old headline and lede stay. The tile map moves from its own "Legislatures" section into the
   hero, beside the address search, where the board draws it, with its source line as the
   caption; the tiles still mean "loaded" (one neutral fill), not a count.
2. **Home lists.** The list of the week's bill actions takes the board's heading "This week". Each
   list names its source and time in its section head, as the board does, and its "See ... by
   legislature" link moves under the list, where the board puts its list links. The closing
   paragraph becomes the board's band: "Paid workspaces", its lede, and the "Kestrel for
   organizations" button to the same page.
3. **Not built on home** (the app has no such figure; building one would add a query): the date
   line above the headline, the tile map shaded by bill actions with its caption, the featured
   floor vote with its party table and seat arc, the week's three counts, the "All N actions"
   link, and the shorter address note with "How lookup works" (the shared address form keeps its
   own note).
4. **The dashboard lede.** The board's lede is built from the summary and makeup panels the page
   already reads: "{bills} bills and resolutions, {enacted} enacted; {party} hold both chambers."
   Each count is the panel's own figure link. The party clause shows only when one party holds
   the majority in both chambers of a two-chamber legislature; otherwise the sentence ends after
   the enacted count. The board's "3 vetoed" is left out: the job stores vetoed bills only per
   chamber of origin, so no one list of bills stands behind the total, and a number must link to
   its bills.
5. **The dashboard layout.** Every panel stays in today's order with its note in the section head
   and its source line last. Sections take the frame's band spacing, and every other one sits on
   a white band that runs the window's width, drawn by a box shadow clipped to the band so the
   page never scrolls sideways. A panel's per-chamber charts and tables sit side by side
   (`.dash-cols`, two columns over about 900 px). This session shows its first three figures as
   the board's three counts and keeps the rest of its line under them. Bars are the board's:
   navy, rounded, 18 px, with the value in its own right-aligned column. Tables lose their boxes
   and keep a rule above each row. The title stays at the site's title size (decision 0447's
   scale), not the board's one-off 72 px.
6. **Chamber makeup keeps the seat bar.** The board draws each chamber as a seat arc. The site's
   arc (`SeatChart`) places every member, which the dashboard does not read; the bar, restyled
   with rounded ends, keeps the same counts with no new query.
7. **Pages with no board** (the dashboards index, district maps, figure pages, and both executive
   orders pages) sit in the same `.dash` wrapper and take the same section heads, tables, notes,
   and empty notes. The maps stay MapLibre with every layer, control, and keyboard path; only the
   frame and its cards change: rounded like the site's menus, raised, with the menu shadow, and
   the zoom buttons 44 px at 900 px and below.

## Consequence

- The home skeleton (`components/PageSkeleton.tsx`, not in this task) still draws the old hero
  and a tile-map block under the lists until it is redrawn to the new layout.
- The figures in point 3 and the dashboard's vetoed count can be added later only with a query
  or a stored figure of their own.
- A new list or panel on these pages takes `section-head k-head` with its source line, and a
  table inside `.dash` or `.home` needs no box.
