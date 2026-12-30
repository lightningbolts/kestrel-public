# 0639 K-605 leftovers: address match, empty states, tap target, hydration

## Context

The December 6 UI/UX pass (`docs/reviews/2026-12-06-ui-ux-audit.md`) left four findings for the
files K-605 did not own:

- **F42.** The person page's voting record, the public bill page, and the workspace bill page drew
  an empty votes list as `<p class="empty box">`, a bordered card where the design spec asks for
  plain text under the section heading. K-605 had already changed the person page's "No bills with
  this member as prime sponsor." to a plain `.empty`.
- **F22.** "Embed this box on your site" was a 20 px `<summary>` with no tap layer at 900 px and
  below, while the other small text controls already took a 44 px hit area.
- **F21.** "416 Sid Snyder Ave SW, Olympia, WA 98504" (the Washington Capitol) produced "No exact
  match. Did you mean one of these?" with the same address as an option, and the suggestions
  appeared twice: in the type-ahead popover and in the "Did you mean" list.
- **F31.** An intermittent React #418 hydration text mismatch appeared on
  `/bills/us/119/hr-185` and a committee page and did not reproduce on a later load.

## Decision

1. An empty votes list is plain text under its heading. It uses `.empty` without `.box`, matching
   the person page's prime-sponsor empty state. Other empty-state uses in files this task does not
   own keep their markup; the pull request lists them.
2. The embed summary gets its own `embed-toggle` class and joins the existing
   `@media (max-width: 900px)` rule that gives `.btn.link`, `.source-toggle-row`, and `.fold-btn` an
   invisible 44 px tap layer. Its drawn size stays the same.
3. One shared address key recognizes two spellings of the same line: lower case, no punctuation or
   repeated spaces, common street types and directions treated as equal ("Avenue"/"Ave",
   "Street"/"St", "Southwest"/"SW"), and ZIP+4 cut to five digits. The finder and the dashboards'
   map locate use it only when exactly one suggestion in the list equals the typed line, even
   among other suggestions: that one becomes the match instead of a choice. The type-ahead popover
   closes when the page's own "Did you mean" list renders, so the options appear once.
4. No proven cause was found for F31, so the bill and committee pages were not changed. Every
   client component those pages render was checked, together with the format helpers they import:
   dates use `formatDate` (UTC), an explicit stored jurisdiction zone, or a fixed default; no
   initial render reads `Date.now()`, `Math.random()`, or a `typeof window` branch for text. The
   failure may come from outside the page code (for example a browser extension), and a blind
   change would trade one intermittent symptom for a real behavior change.

## Consequence

The empty votes states read as plain text at every width, the embed summary meets the 44 px touch
target without growing, and a reader who types the Capitol line is taken to its districts instead
of being asked to choose the same address. K-605's other empty-state boxes and the unproven
hydration report stay open for the files and evidence a later task can own.
