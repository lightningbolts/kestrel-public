# 0621 Every bill lists its code changes; the RCW walk reads fixed-width names

## Context

The owner found Washington bills showing no link to the RCW, and few U.S. Code links. Production
held 25,000 RCW links for the 2025-26 biennium (2,828 of 3,757 bills), but:

- The bill page listed code changes for Congress bills only (K-574 left state bills to the text page).
- 3,353 of the 8,407 RCW sections bills cite had no stored node, and the pages drop links to a
  missing node. The Code Reviser names folders in fixed-width columns: a lettered title fills the
  space before the dot ("RCW 9A. 04 CHAPTER") and a three-digit chapter the space after it
  ("RCW 10 .101 CHAPTER"). The walk required both spaces, so every lettered title (9A, 28A, 28B,
  62A, 70A, ...) and every three-digit chapter was skipped without an error.
- Every RCW run ended "partial" on about 200 `…999` files, which are subchapter headings, not sections.
- A cold `/law/us` failed the web role's 2 s statement timeout: the bills list aggregated every
  link's version and section (46,000 rows for the 119th Congress) before applying its limit.

## Decision

- One `BillCodeChanges` component lists the code sections a bill's latest version changes (or the
  newest version with links), grouped by kind, twelve per kind before "Show all", on the public and
  workspace bill pages, for every jurisdiction with a stored code.
- The RCW name patterns allow an optional space on each side of a dot, and a six-digit section
  number ending in 999 is a heading, not a node.
- `statuteBills` picks the page of bills first and reads versions and sections for those bills only.

## Consequence

The next RCW walk (weekly on Sunday, or a manual run after deploy) fetches the missing titles and chapters (their files have no stored stamp),
and the existing links show on bill and section pages without a links rebuild. RCW runs end clean,
so the publish-date skip works again. The U.S. Code root bills list runs in about 0.5 s.
