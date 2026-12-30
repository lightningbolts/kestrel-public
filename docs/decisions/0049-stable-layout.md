# 0049 Stable layout and one control height

## Context

The owner found that choosing an option of a different length in a dropdown moved the components beside it. Control heights also differed: a select was about 30 px, a button and a field about 36 px, a segment about 31 px. Containers were used inconsistently across pages, captions often repeated their headings, and a menu or dialog could move or widen the page. The owner asked for these rules to be written into the design spec.

## Decision

- **Design spec changes (owner's request):**
  - Section 10 gains "Stable layout": choosing, hovering, or focusing a control never moves anything else.
  - Section 4 gains "Controls" (36 px, 28 px small) and "Containers" (which content gets a box, where headings and view switches sit, no box in a box).
- **Select:** `MenuSelect` stacks every option label, hidden, in one grid cell under the chosen one. The closed button is therefore as wide as its longest option, and nothing is measured in script. A label too long for the column is cut with an ellipsis.
- **Dialogs and menus:** the page always reserves the scrollbar's space (`scrollbar-gutter: stable`), so the side panel and dialogs no longer widen the page when they stop it scrolling. Menus and the search dialog scroll their own list with `scrollWithin` instead of `scrollIntoView`, which also scrolled the window. Focus goes back to the opener with `preventScroll`.
- **Selected states:** they no longer change font weight. That covers the public navigation (underline only), the folder tree (a 2 px ink rule on the left), and tabs (ink color and the bottom rule). A bold label is wider and pushed its neighbours.
- **Control height:**
  - `--control-h` (36 px) and `--control-h-sm` (28 px) set the height of buttons, text fields, selects, and segments.
  - A segmented control gets its height from its segments, so it can still wrap at phone width.
- **Tests:** `apps/web/test/stable-layout.test.tsx` checks the select's sizing cells, that no selected-state rule changes font weight or size, and the shared height.

## Consequence

A select with one very long option is wide even when a short one is chosen; the ellipsis keeps it inside its column. Two rules are written but not yet applied to every page: the container rule and "Say it once" (design spec 10), which bans captions that repeat their heading. Auditing each page against them is task K-42.
