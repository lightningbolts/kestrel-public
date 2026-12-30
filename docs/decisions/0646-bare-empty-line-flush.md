# 0646 A bare empty-state line lines up with its heading

## Context

`.empty` was a box class: 20 px of padding so the text lines up with other box contents (design spec section 4, "Containers"). K-613 (decision 0641 era, PR 674) took the box off some empty states so they print as plain text under their heading, but kept the class, so the padding stayed. On 2026-12-07 the owner asked why "No votes on this bill yet." and "Your saved address is in ..." sat 20 px in from their headings on the bill page.

## Decision

`.empty` sets only color and margin. Box padding applies to an empty state that is a box (`.box.empty`) or sits in one (`.box .empty`), at 20 px and 16 px at 640 px and below. Area rules that already zero box padding (bills, workspace, votes) and the home page's own bordered empty card are unchanged.

## Consequence

The 23 bare empty-state lines (bill, law, executive order, person and workspace pages, the vote record and the timeline) start at their heading's left edge. The 103 boxed empty states keep their padding.
