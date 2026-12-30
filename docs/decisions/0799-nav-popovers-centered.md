# 0799 Public nav popovers center under their triggers

- Date: 2026-12-19
- Task: K-896
- Replaces the per-group alignment of decision 0789

## Context

K-888 (decision 0789) gave the three public nav popovers fixed alignments: Legislators opened from its
trigger's left edge, Law centered, and Explore opened from its right edge, so the 440 px cards could
not cross the viewport at 1240 px, the narrowest width with the header row. At common desktop widths
this made the three menus look inconsistent: two sat off to one side of their buttons for no visible
reason. The owner asked for all three to center.

## Decision

Every group popover centers under its trigger. `NavGroup` measures the open card before paint and,
only when centering would bring it within 16 px of a viewport edge, sets `--nav-shift` so the card
slides just far enough to fit. The per-group `align` setting is removed.

## Consequence

At 1440 px and other common widths all three popovers are centered. Near 1240 px a card next to an
edge slides the least distance that keeps it on screen, measured in a layout effect, so it never jumps
after it appears. The phone Menu below 1240 px is unchanged.
