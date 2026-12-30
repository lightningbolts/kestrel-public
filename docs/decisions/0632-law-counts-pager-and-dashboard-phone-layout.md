# 0632 Law counts, the bill pager, title case, and the dashboards on phones

- Date: 2026-12-07
- Task: K-604

## Context

The full UI/UX pass of December 6, 2026 (`docs/reviews/2026-12-06-full-pass.md`) found the law
pages and the dashboards disagreeing with themselves or failing on a phone. On a chapter, the facts
box counted 36 distinct bills but the treemap counted 65 bills "behind this view"; at the root the
same pair read 2,828 and 3,124. The treemap sums each part's count, so a bill that changes two
sections or titles is counted twice, while the list counts each bill once. The law list stopped at
200 rows with no pager, though design spec section 4 says every long list pages. Statute headings
printed the Code Reviser's all-caps captions as the page title. A section's History field joined
every stored version's history with no separator, so each session law appeared twice, and the Cites
field read the reference table alone even when the text named sections Kestrel stores. Below
640 px the treemap drew labels at 6 px. On the dashboards, the map controls, date slider, map,
attribution, and address field ran 17 px past a 375 px page, each "Every legislature" row stood
about 239 px tall, the district table repeated the chamber name on every row, and a nonpartisan
chamber said "Nonpartisan members hold a majority".

## Decision

1. **Name the two law counts.** The facts box on a section says "Bills that amend this section"
   and counts distinct bills. The treemap's legend says the shaded total counts a bill once for
   each part it changes, and the list below says it counts each bill once. The number is not
   presented as another total of bills.
2. **One pager for a code's bills.** `/law/wa` and `/law/us` use the same keyset pager as `/bills`
   (`components/Pager`), 50 bills per page, after the last bill shown and in the same order
   (latest action first, then identifier, then id). The pager keeps the view, session, and "My
   bills" choice, but does not write a default `?view=` into the address, so a phone keeps opening
   the outline. The bill rows stay the ruled `.t` layout and bill numbers use the monospace
   `.bill-no` style.
3. **Headings display in title case.** `displayHeading()` turns an all-caps stored caption into
   title case for display and leaves a mixed-case caption as stored. "RCW", roman numerals, and
   tokens with a figure or a full stop (`49.46`, `U.S.C.`) keep their capitals. It applies to the
   page title, the tab title, the breadcrumb level, the child tables, the treemap and icicle labels,
   and the outline.
4. **History is distinct session laws, and cites come from the text too.** `dedupeHistory()` splits
   a section's stored history on semicolons and newlines, splits a missing separator at a new year,
   and prints each session law once. `statuteCites()` adds every `RCW nn.nn.nnn` in the section's
   text that `core.statute_nodes` holds, and the text links only those stored cites, so no link
   leads to a missing page. The "any session" table excludes the chosen session and is titled
   "Bills that change it in earlier sessions".
5. **The outline is the phone default.** With no explicit `?view=`, a page renders the treemap for
   a wide screen and the outline below 640 px from the same server HTML. An explicit view wins at
   every width, and the phone's view segment marks Outline as current.
6. **The dashboards fit 375 px.** The map, controls, slider, address row, attribution, and page
   panels cap at `max-width: 100%` with `min-width: 0`; the toolbar and view actions wrap; the two
   date fields share a row that can shrink. The legend is a `<details>` that is open on a desktop
   and folded under a "Legend" summary on a phone. The Every legislature table stacks at phone
   width: the legislature on its own line, then Bills, Enacted, and Last 7 days on one row, with
   the rest of the columns hidden, so a row stays under 100 px.
7. **District rows carry only the district.** The table strips the chamber prefix from the stored
   district name ("Belknap 01", not "New Hampshire State House District Belknap 01"). Under the
   map, a chamber with sitting voting members who have no `district_id` says how many it could not
   place: New Hampshire's House uses the floterial wording, every other chamber the plain wording.
   The count reads `core.person_roles` (current roles, voting, `district_id is null`).
8. **No majority line for a nonpartisan chamber.** A chamber whose seats are all nonpartisan omits
   the majority note entirely; the trifecta note stays absent everywhere.

## Consequence

The law page's counts now say what they count, and every bill in a code is reachable 50 at a time.
A phone opens the code as a readable outline, and its history and cross-references are complete and
linked. The dashboards no longer scroll sideways at 375 px, their rows are compact, and a map that
cannot place members says so rather than showing a smaller membership than the dashboard. The K-606
data task can link floterial members later; this display stays honest either way.
