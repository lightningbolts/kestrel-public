# 0516 One sliding highlight in menus and the folder tree, and a gap between tree rows

- Date: 2026-12-04
- Task: K-463

## Context

The owner found the menus abrupt: in every dropdown the hover shade jumped from option to option, while the segmented controls slide one thumb between segments (decision 0463). The workspace folder tree had the same jump. In the tree, the current folder's shade and a hovered row's shade touched with no gap, so "All tracked bills" (current) above a hovered "Recently viewed" read as one block.

## Decision

1. Each listbox menu (`MenuSelect`, `MultiMenuSelect`, `PositionSelect`), the Track and Follow menus (`PickButton`'s `.pick-menu`), the workspace menu (`.menu .drop`) and the folder tree draw their hover shade as one highlight that moves and resizes from row to row. It is the host's `::before`, placed by four custom properties from `lib/glide.ts`, so it scrolls with a long menu and adds no element to a listbox. It uses the segmented thumb's easing curve over 200 ms, a little quicker than the thumb's 280 ms because it follows the pointer.
2. In a listbox menu the highlight sits on the active option, which both the pointer and the arrow keys set. In the other menus and the tree it follows a mouse or pen and a keyboard's focus ring, and fades after 80 ms off any row, so crossing the gap between two rows slides instead of blinking. The first place, and a place after it faded, is set at once and fades in.
3. A touch never places the highlight, so a tap leaves no shade behind on a phone, and each row keeps its own `:hover` shade there.
4. Under `prefers-reduced-motion` the highlight moves at once.
5. The checked option keeps its check mark. The current folder keeps its own shade, drawn over the highlight.
6. Two adjacent rows in the tree keep a 4 px gap (`.tree .item + .item`), at every width.
7. The menu state rules carry the same `:not(#_)` guard as the base listbox rule (decision 0514), so they win over it.

## Consequence

`apps/web/test/k463-menu-glide.test.ts` checks the placement math, the styles (including the reduced-motion rules and the guard), the tree row gap, and that each menu and the tree use the glide. A new menu or row list gets the same motion by calling `useListGlide` or `useHoverGlide` and adding its host to the `::before` rules.
