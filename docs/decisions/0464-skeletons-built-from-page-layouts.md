# 0464 Loading skeletons built from their pages' own layout classes

- Date: 2026-12-03
- Task: K-406. Revises decisions 0068, 0153, and 0201 where this file says so; the slow, faint
  shimmer, its stop under reduced motion, the held height (K-179), and the width table stay.

## Context

The K-377 to K-383 redesign (decisions 0447 to 0455) changed every page's type, spacing, heads,
columns, and bands, and made the header sticky. The skeletons still drew the old shapes: a 36 px
title over a boxed table, the bill filters in a box over the list, a 320 px aside, 4 px corners. So
each page jumped sideways and down when it arrived. The old skeletons copied each page's sizes into
their own `.sk-*` rules, which is how they drifted: nothing tied them to the page's rules.

## Decision

1. **A skeleton is its page's layout with the words swapped for bars.** `components/PageSkeleton.tsx`
   renders the page's own wrappers and classes (`.crumbs-row`, `.head`, an `h1`, `.meta`,
   `.bill-area bill-browse`, `.home-top-grid`, `.pp-sec pp-band`, `.pp-cols`, `.dash dash-bands`,
   `.vote-band`, `.ws-area ws-settings`, and so on) and real tables in the page's table classes. Each
   run of words is a `.sk-text` bar 0.72em tall inside the element that would hold the words, so the
   line heights, margins, gaps, columns, and padding come from the page's own rules. Controls,
   photos, and charts are blocks at the control tokens' heights (`--control-h`, `--control-h-sm`)
   and the redesign's radii (999 px pills, 22 px fields, 26 px for the bills search, 14 px cards and
   chart frames, 4 px bars). Every block is hidden from screen readers, which hear one "Loading".
2. **The frame classes sit on the pin, not on `<main>`.** Several redesign rules select the page's
   direct children (`.page > .head + .pp-sec`, `.page:has(> .ws-area)`). The skeleton's `<main>`
   only holds the old page's height (K-179); its `.sk-pin` carries `page`, `page page-reading`, or
   the home page's `home`, so those rules reach the skeleton. `lib/page-loading.ts` still reads
   widths back from a real page's `<main>`.
3. **The pin sticks under the sticky header** (`top: var(--sticky-top)`, decision 0466): 57 px on
   the public site, 56 px in a workspace, and 0 in a workspace at 640 px and below, where the
   account bar scrolls away.
4. **One shape per kind of redesigned page.** The table in `lib/page-loading.ts` maps every route to
   one of 31 shapes (home, bills, bill, text, person, vote, ws-folder, ws-tabs, and the rest), and a
   workspace route also to its area class. `SKELETON_LAYOUT` lists each shape's layout classes.
   `/reps/[id]` redirects to `/people/[id]`, so it takes the legislator's shape.
5. **The test ties them together.** `test/k406-skeletons.test.tsx` checks, for every route in the
   table, that the skeleton renders its layout classes and that the page (its `page.tsx` and every
   component it imports) still uses each one, so renaming a page's layout class fails until the
   skeleton follows. It also checks that the skeleton's CSS uses no literal color and only the radii
   above.

## Consequence

- The skeleton follows a page's spacing rules automatically; a change to a page's columns or bands
  inside the classes it shares moves the skeleton too.
- A skeleton is only as close as its shape: where a page's layout depends on its data (a bill's
  text with or without the version path, Your legislators with or without districts, a workspace
  home with or without the "new" bar), the skeleton draws the common case.
- Every route in the public route group already had a skeleton. The routes outside it (`/account`,
  sign-in, sign-up, invitations, the workspace picker) render outside `PageLoading`; none was given
  one, and their server times were not measured against production data in this task.
- `.sk-line` stays for the side panel's loading lines (`components/SidePanel.tsx`).
