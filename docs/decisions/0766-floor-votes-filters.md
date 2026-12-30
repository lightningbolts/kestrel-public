# 0766 Floor votes laid out and filtered like Bills and Hearings

- Date: 2026-12-14
- Task: K-858

## Context

The floor votes page (decision 0131, K-326, K-596) had its own layout: a Legislature menu in the
header, then two segmented rows (vote type, chamber) over the list, with no search, no result
filter, and no dates. Bills, Hearings, and Executive orders share one layout: a search row across
the top, the filters folded in a 270 px column on the left, and the list beside them, with a
sentence over the list that says what narrows it. Floor votes was also missing from the Law menu
and the Law page.

## Decision

- `/votes` uses the shared layout (`.bill-browse.vote-browse`, `.bill-filter-form`). The filters are
  Legislature (menu), Chamber (segmented, short names: "House"), Vote type (All votes or
  Appointments), Result (Any, Passed or adopted, Failed or not adopted), and the dates voted.
  The search matches words in the motion or, through the bill list's own match (`billSearchSql`),
  the roll call's bill: a bill number on its key (rule 6) or words in the bill.
- The appointments list offers no result filter: an appointment confirmation has no stored result
  (decision 0624), so the filter would hide every row.
- The address holds every filter. The plain list keeps its shared cache key; dates and result add
  to the key; a search reads the database directly, as on Bills and Hearings.
- Each filter is a condition on the floor roll call index's own walk, per chamber, so two
  chambers still page as one (K-326, decision 0399).
- Floor votes is a card in the Law popover (an odd last card spans both columns), follows
  Hearings in the Menu, and has a section on the Law page. Its figures (legislatures with floor
  roll calls, newest roll call) come from one index probe per chamber, never a count over
  `core.votes` (rule 25). The hub's cache key moves to `hub-v2` for the new shape.
- Every filter label has one size, line height, and gap whether it is `.label` or
  `.label-inline`, which fixes Legislature and Chamber sitting at different heights on Bills and
  Hearings below 1,121 px.
- On phones, the floor vote rows drop the desktop column widths and cell padding that had pushed
  Result onto its own line.

## Consequence

The total count on the Law page waits for a precomputed count; a live count over every roll call
would break rule 25. Search over motion words reads each roll call of the legislature that the
other filters leave, so it does not go through the shared cache.
