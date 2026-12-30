# 0847 The live-check fixes: review links, titles, saved bills, heading source, and layout

- Date: 2026-12-22
- Task: K-946

## Context

The owner checked the live site on 2026-12-22, signed in and signed out, and listed layout and
review defects. The spec covers most of the parts (design spec sections 3, 4, 7, 9, and 10), but
left a few details open: how a review tag links from a table row, which control remains when a
bill is saved in this browser, where a state code's short name comes from before any law page has
loaded the process-wide code list, and how a phone refusal toast sits against the page frame and
the upgrade card. The brief reserved decision 0847, but `make decision-number` returned 0847 here
(the higher number already on this branch).

## Decision

1. **Review position links to the comparison.** `TriageLines`' ReviewRow button uses `reviewHref`
   (and the cutoff row keeps its positions anchor). The workspace bill page passes
   `reviewHref` to PositionEditor and PositionView, using the position's `bill_version_id` and the
   newest live version; `BillTable` builds the same link from `client_id`, `position_version_id`,
   and `newest_version_id` on each row. `ReviewFlag` renders an anchor when it has a link.
   "Mark reviewed" sits 10 px clear of the tag and is inline beside it.
2. **Bill titles are never clamped.** `.bill-title-clamp` wraps its full text (keeping the line
   height and descender room); the header grid stacks the actions under the title at 1024 px and
   below, so the title gets the width first. The K-953 title grid and citation rules stay.
3. **One saved control.** When this bill is saved in this browser, the separate Save/Saved toggle
   is not drawn; the `Saved (N)` drawer is the one control and its Remove takes the bill out.
4. **The code heading reads its short name from the rows.** `billStatutes` reads
   `core.statute_codes.short` alongside each link, `statutePaths` carries it, and
   `BillCodeChanges` names the code from that value (falling back to the built-in codes for
   Washington and the U.S. Code) instead of depending on a previous law page having populated the
   module-level `CODES` map.
5. **The rest of the live-check layout fixes** live in the owned components and styles: Activity
   position cells widen and wrap; Board position marks wrap inside their cards; the folder toolbar
   puts Density beside View and lays the filters in a 3-column grid (2 columns without Owner, one
   column on a phone); the bulk bar has two balanced rows at desktop width and becomes one
   scrolling line on a phone via `display: contents`; the workspace bill side column suppresses
   the extra caret on `details.more` and `.source-disclosure`; `Previous change` and `Next change`
   share a `.diff-nav`; single compare sponsors use `.plain-list`; the votes result column is
   8 rem at desktop and phone hearings rows have square plain rules; the two filter dates use a
   wrapping flex row with a 120 px basis and compact padding so they sit side by side; `.scroll-x`
   shows custom thin scrollbars and local/scroll edge shadows, and Gantt tick labels near the right
   edge align to their tick.
6. **Comparison hash and citations.** `DiffView` reads `#change-N` on mount and on `hashchange`
   through `changeFromHash` to set the current change. `CopyCitationButton` normalizes an official
   source address through `new URL(...).href` (falling back to `%20` for spaces) so both plain text
   and HTML links encode a raw space without double-encoding `%20`.
7. **K-949 review follow-ups.** On a phone a toast spans `left: 16px` to `right: 16px`; every
   `[data-upgrade]` card has `border: 1px solid var(--line)` and `border-radius: 14px` (the tree
   card uses the same radius); below 640 px `.recent-head` stacks the heading and link; list
   rename labels have no bottom margin so the Rename button's bottom aligns with the field.
8. **Separate commits.** `infra/worker/slot.sh` measures its wait in milliseconds with
   `date +%s%3N` (its existing test is unchanged and a deterministic clock test covers the late
   start). `test/k433-chrome.ts` spawns Chrome detached, ends its whole process group, waits in
   bounded steps for every process to exit, removes the profile after that, and sweeps this user's
   own unused `kestrel-chrome-*` folders older than two hours on each launch.

## Consequence

- `test/k917-pages.test.tsx` now expects the review-row button to use `reviewHref`, and the K-919
  saved tests expect no second Saved toggle (the drawer's Remove is tested for a refusal). These
  are behavior changes the task asked for; no test was skipped or loosened.
- `test/k946-*` covers the new behavior, including the shared `test/k946-live.test.tsx` page and
  screenshot pass. No migration.
