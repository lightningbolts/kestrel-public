# 0855 Footer groups slide open and shut on phones

- Date: 2026-12-22
- Task: K-955
- Changes: decision 0791, the footer's motion only

## Context

K-886 gave the phone footer an animated panel built on a button, which did not work with scripts
off. K-890 (decision 0791) put the native `<details>` back and removed the animation with it. The
owner asked for the animation back on 2026-12-22.

## Decision

The groups stay native `<details>` elements. On a phone a tap slides the group's links open or shut
over 200 ms on the site's one motion curve (`--ease`). The slide starts from the current height, so
a second tap turns it back without a jump. Nothing slides when the page loads. Desktop, reduced
motion, and scripts off keep the browser's own instant toggle.

The slide is a script animation on the list, not a `::details-content` rule, which decision 0525
rules out.

## Consequence

Everything else in decision 0791 stands: the markup, the no-script behaviour, and the desktop grid.
