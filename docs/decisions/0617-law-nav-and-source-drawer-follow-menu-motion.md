# 0617 The Law nav popover and the source drawer follow the standard menu motion

## Context

K-585 added a "Law" item to the public nav whose popover was a CSS-only hover panel: a 150 ms
opacity and visibility transition, no `drop` keyframes, no fade-out ghost, no gliding highlight,
and no Escape or outside-click close. K-584 turned the multi-source drawer into an absolute
popover with no open motion, and its unified disclosure restyle overrode the boxed and folded-list
summaries' full-width padding (K-321, decision 0058), shrinking them to small inline chips.
Every other Kestrel menu opens with `drop 120ms var(--ease)`, fades out through
`lib/menuExit.ts`, and moves one highlight between rows with `lib/glide.ts` (decisions 0516, 0525).

## Decision

- `LawNavItem` renders its popover only while open (hover, keyboard focus), drops it in with
  `drop 120ms var(--ease)`, fades it out with `useExitRef` and `drop-out`, glides one highlight
  between the cards with `useHoverGlide`, and closes on pointer leave (140 ms grace), focus
  leaving, Escape (focus returns to "Law"), an outside click, or a followed link. It centers with
  the `translate` property so the keyframes' `transform` plays on top of the centering.
- The open source drawer drops in with `drop 120ms var(--ease)`. It is a native `<details>`, so it
  closes at once, with no fade on `::details-content` (decision 0525).
- `details.more` and `details.box` summaries keep a full-width row, padded 12 px 20 px at row size,
  with K-584's rotating caret.
- `test/k473-highlights-motion.test.ts` lists the new popover, drawer, ghost, and glide host, so a
  later change cannot drop them silently.

## Consequence

The Law popover is not in the server HTML; without scripts, "Law" is a plain link to `/law`, which
lists the same sections. Touch pointers follow the link instead of opening the popover.
