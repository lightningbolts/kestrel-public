# 0635 The footer stays put when paging, and pagers share one spacing

- Date: 2026-12-06
- Task: K-608. Amends decision 0526.

## Context

Decision 0526 keeps the pager's row of links still on a quick run of Next clicks. When the new page
was shorter, it set the body's `min-height` to the old page's height. The pager stayed still, but
the footer did not: `.site-foot` sits at the bottom of the body (`margin-top: auto`), so it dropped
by whatever the page lost. In production, four Next clicks on `/executive-orders` moved the footer
from 515 to 556, 619, and 556 px on screen while the pager stayed at 402 px. The space around pagers
also varied: the source line sat 8 px under a pager on most lists and 20 px on a person's page, and
a list ended 40 to 94 px above the footer.

## Decision

1. **Room under the footer, only as much as needed.** On restore, the pager works out how far the
   window must scroll. If the page is too short to get there, the footer's bottom padding grows by
   exactly the missing pixels (`--pager-hold` on the root, read by `.site-foot-in`). Everything from
   the pager to the footer's top keeps its place. A page that is shorter but still tall enough adds
   nothing.
2. **The room goes back without a jump.** As the reader scrolls up, the room shrinks to what the
   window still reaches, never past the window's bottom. It is gone when the pager leaves the page.
3. **One spacing.** Every page ends one section gap (`--section-gap`, 80 px, 48 px at 900 px and
   below) above the footer, the same gap that separates sections. A source line under a pager sits
   16 px below it, public and workspace.

## Consequence

The body's height is never held by the pager. The hearings week pager, which shares its row with
the source line, keeps its layout.
