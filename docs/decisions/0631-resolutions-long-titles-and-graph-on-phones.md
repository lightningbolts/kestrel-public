# 0631 Resolutions, long titles, and the graph on phones

## Context

The full UI pass (docs/reviews/2026-12-06-full-pass.md, findings F11, F13, F14, F23, F37, F33, F34)
found four bill-page gaps the first audit did not cover. A one-chamber resolution was drawn on the
eight-step bill path and still offered testimony and fiscal panels after adoption. A bill with no
short title put a multi-line official title in the 56 px heading and then said no description was on
file. The connections graph scaled its labels to 6 to 9 px on a phone, used a middle dot in its edge
labels, sat in a box, and repeated the Graph/List switch with a second "Read this as a list instead"
link. U.S. bill text kept the PDF's hard line breaks, so each printed line became a short paragraph.

The stored data already separates a simple resolution from a joint or concurrent one.
`core.bills.classification` holds `resolution` for one chamber's own measure, and `joint resolution`
or `concurrent resolution` for the measures that visit both chambers. The stage machine stores an
adopted simple resolution at `passed_origin`, its final step.

## Decision

- A bill whose classification includes `resolution` (but not `joint resolution` or
  `concurrent resolution`) is a simple resolution. Its bill page and embed card use a two-step path,
  `Introduced` and `Adopted`. Once adopted, the weigh-in box says "This resolution was adopted on
  {date} and needs no further action." in the long date form, and the fiscal note and "Who signed in"
  panels are left out. Joint and concurrent resolutions keep the full path and panels.
- A bill page clamps its title to two lines. When no description is stored, the full official title
  is the first line of "What it does" instead of the empty-state sentence. The tab title is cut at
  120 characters with an ellipsis.
- The connections graph writes "Similar, 85%" and "Other state, 85%", keeps its labels inside the
  view box, and opens on the List view below 640 px unless the address asks for `?links=graph`. The
  bordered box and the duplicate list link are gone; edge labels hide when the SVG is scaled below
  760 px.
- The bill page's hearings table stacks its rows on phones like the bill list, with each cell's
  column name beside it.
- The bill-text renderer joins printed lines inside a paragraph. It keeps a break before `(a)`,
  `(1)`, and `SEC. n.` marks, at blank lines, and after a stored paragraph break, and preserves every
  stored line's citation anchor. The stored text never changes.
- The two check-only findings stay in ingest. The web prints the stored `core.bills.stage`; it does
  not derive it, so SB 5831's "In second chamber" is the stage machine's forward-only result. The
  version timeline prints the stored diff's word counts; it does not compute them, so H.R. 185's
  large introduced-version counts describe the stored introduced text or diff.

## Consequence

A resolution reads as a short, complete record instead of a stuck bill. A long official title no
longer fills the page, and its full text is still present under "What it does". Phones get the list
that stays readable, while the graph remains available above 640 px and by an explicit `?links=graph`
address. Bill text paragraphs read as prose without losing cited-line anchors. Ingest keeps its
existing stage and diff behaviour; a later ingest task can revise those stored values without a
second web change.
