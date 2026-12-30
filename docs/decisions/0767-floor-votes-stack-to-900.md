# 0767 Floor votes stack up to 900 px instead of scrolling sideways

- Date: 2026-12-14
- Task: K-858 (follow-up)

## Context

From 641 to 1,024 px the floor vote table had a 54rem minimum width (K-330) and scrolled sideways
in its box, so the Aye and Nay column sat off screen at 768 px. From 1,025 to 1,120 px it fit
only by squeezing Motion. Bills and Hearings fit their width at every size (Bills stacks to
820 px, decision 0402), and decision 0766 made `/votes` share their layout.

## Decision

- Up to 900 px the floor vote list is the ruled stack the phone layout already used: date,
  chamber and result on one line, then the bill, the motion, and the Aye and Nay bar, which is
  capped at 24rem.
- From 901 px the table uses the narrow column widths that 0766 set beside the filter column, so
  Motion keeps about 285 px or more. The 54rem minimum width and the sideways scroll are gone.

## Consequence

The floor vote list never scrolls sideways. The K-330 and K-451 stylesheet tests that pinned the
54rem minimum now check the stack instead.
