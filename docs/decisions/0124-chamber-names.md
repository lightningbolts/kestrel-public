# 0124: Chamber names and at-large seats

## Context

The 2026-11-25 live-site user test found that the web app hard-coded Washington's words. The
`/people` chamber filter showed "Lower chamber" next to "Senate" whenever the legislatures in view
named their lower chambers differently (F-05). Several screens printed "House" for the Assembly
(California, Nevada, New York, Wisconsin; New Jersey's General Assembly) and the House of
Delegates (Virginia, Maryland, West Virginia), and an at-large seat read "District AL" (N-06).
Design spec section 6 says "House or Senate" for the makeup chart's control, which was written
for Washington. The spec does not say what a filter over several legislatures should call a
chamber whose name differs among them.

## Decision

- Every state screen names a chamber by its own `core.chambers.name`, through one helper,
  `apps/web/lib/chambers.ts`. "House of Representatives" is shortened to "House"; every other name
  is shown whole ("House of Delegates", "Assembly", "Legislature"). The old `chamberLabel` shortened
  any name starting with "House", so it printed "House" for the House of Delegates; it now calls the
  helper.
- Section 6's "House or Senate" is read as "the chamber's own names": California's makeup chart
  offers Assembly and Senate.
- A filter or sentence over several legislatures uses the name they share. Two different names are
  joined with a slash ("House / Assembly"). Three or more, or no legislature chosen, read
  "House / Assembly" for the lower side and "Senate" for the upper side. Both sides always come from
  the same rule, so a generic word never sits beside a named chamber. (Wording from Neon.)
- An at-large seat (district code `AL`, or `AK-AL` for the U.S. House) reads "At large" on member
  cards and pages, "at large" inside a line ("Representative, at large, Alaska"), "Assembly at
  large" in the "Your legislators" heading, and "At-large congressional district." on that page's
  U.S. House line. (Wording from Neon.)
- Congress-only words ("U.S. House", "U.S. Senate", "House Clerk") stay as they are.

## Consequence

New screens that show a chamber or a district call `lib/chambers.ts` instead of writing "House",
"Senate", or "District" themselves. Member titles and their short forms ("Rep.", "Sen.") are not
chamber names and are not covered here.
