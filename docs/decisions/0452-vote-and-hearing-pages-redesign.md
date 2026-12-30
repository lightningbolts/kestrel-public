# 0452 The vote and hearing pages on the redesign boards

- Date: 2026-12-02
- Task: K-381. Builds on decision 0447; every meaning it and decisions 0048, 0399, and 0402 fix stays.

## Context

The owner approved the redesign mockup on 2026-12-02. Its Vote board (a House roll call) and
Hearings board (Ohio's next 7 days) restyle `/votes/[id]` and `/hearings`; `/votes`, the floor
vote list, has no board of its own. The boards differ from the design spec in places, and a few
of the boards' details either need data the pages do not read or prose that only fits the one
sample on the board.

## Decision

1. **Bands without changing the page frame.** `PageShell` is shared, so the vote page wraps its
   sections in `.vote-page`, and a white band (`.vote-band`) paints `--raised` to both window edges
   with a shadow clipped to the band's height (`clip-path: inset(0 -100vmax)`), so the band needs
   no full-width container and makes no sideways scroll. The result and the "Broke with their
   party" (and "Changed sides") sections sit on bands; Every seat, the roll call, and Other votes
   sit on the page. Boxes inside `.vote-page`, `.floor-votes-page`, and `.hearings-page` lose their
   fill and rim, so the tables read as ruled lists. The workspace vote page, which shares the
   sections, keeps its boxes around the tables; Every seat loses its box there too, because the
   controls' new row lives in the shared component.
2. **The spec wins where the board differs.** The tally stays at the spec's 44 px figure (the board
   draws 88 px); the vote bar keeps `--yea`, `--nay`, `--nv` (the board's nay is the pale navy
   `--s2`); a row that broke with its party keeps the spec's 3 px `--warn` bar and also takes the
   board's `--broke-bg` tint, the token made for it.
3. **Every seat's controls in one row**, each with its label above it (Seat view, Color seats by,
   Highlight committee), as the board draws them. The segmented controls keep their names for
   screen readers on the `nav`; the visible label is `aria-hidden` so it is not read twice. The
   color and committee controls keep their own box so K-326's hidden-in-place rule still holds.
   On the vote page the chart's legend runs in one centered row under the chart.
4. **The roll call search label is read aloud and shown as the placeholder**, as on the board.
5. **The hearings lede is built from the page's rows in Neon's words** ("17 committee hearings in
   the next 7 days, starting Dec. 2 at 9:00 AM Eastern."), counting hearings not cancelled, with the
   month written as the board writes it (Dec., March) and the zone's generic name without "Time".
   It shows only on the first week's page and only when every counted hearing has a committee; a
   later week, a floor session, and an empty week keep today's page with no lede, since the board
   gives no words for them. Each committee's line under its name now reads "chamber, room", from
   the chamber the hearings query already returns.
6. **The vote page's lede is not built.** Neon's sentence ("Agreed to, 249 to 176: 202
   Republicans, 46 Democrats, 1 independent aye; 165 Democrats, 11 Republicans nay.") uses a result
   word the data does not store ("Agreed to") and fits one passed motion; failed votes, amendments,
   and ties need their own words.

## Consequence

- No route, query, or control changes; the page reads what it read before.
- `lib/seats.ts` still mixes the pale party fills from the party colors rather than reading
  `--dem-pale`, `--rep-pale`, and `--ind-pale` (decision 0447's note); that file is not part of
  this task.
- The board's "Show all 57" under Broke with their party, the links on the party table's counts,
  and the collapsed "N bills on the agenda" rows are not built: the pages list every row today and
  have no such links or filters.
