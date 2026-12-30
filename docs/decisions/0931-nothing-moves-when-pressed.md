# 0931 Nothing moves when pressed: one confirm dialog, loading in place, and the workspace's left edge

- Date: 2026-12-25
- Task: K-1067. Builds on decisions 0049 (stable layout), 0397 and 0813 (the confirm step), 0528
  (skeletons), 0906 (a list that is loading), 0927 and 0928 (the lighter workspace and topic page).
  Replaces point 1 of decision 0912, the in-row question of decision 0397, and the parts of
  decisions 0919, 0927 and 0928 named below.

## Context

The owner reviewed the live workspace after K-1063 to K-1066 and found that it broke rules the design
spec already has. The row highlight stopped short of the row's ends, so the bill number and the
position menu stuck out of it. A row's box, words and menus sat on different lines. Remove turned into
a question inside the row and pushed it open. "Years and chamber" jumped to a new line when opened.
Choosing a client on the Dashboard changed the title and dropped a menu, which moved the client
switch. The topic pages showed a bordered box that said "Searching", gave no sign for over a second
after a filter, and lost the reader's place; Followed legislators showed "Counting new activity". The
owner also asked for the workspace's content, not its rule, to line up with "Kestrel".

## Decision

1. **The left edge (owner's decision).** The view starts where the wordmark starts. The sidebar's rule
   stands one gutter (28 px) to the left, and the sidebar is 228 px wide. `--ws-side`, `--ws-line` and
   `--ws-edge` in `styles/workspace.css` hold it; the account pages, `/w` and the full Ask Kestrel page
   use the same line.
2. **One confirm dialog.** `components/ConfirmDialog.tsx` asks every such question, in the middle of
   the screen at every width, with the focus on Cancel. The button that opens it stays as it is. It now
   also guards deleting a diff note or a saved view, revoking the calendar link or a connected
   assistant, clearing the viewing history, and taking a rulemaking off a list, which asked nothing or
   asked in a card. The no-script question (decision 0813) is unchanged.
3. **What a button opens floats.** `components/CardMenu.tsx` is a native `<details>` whose card lies
   over the page. "Years and chamber" and "Rename or archive" use it.
4. **Controls beside a title do not depend on it.** The Dashboard's title is always "Dashboard" and the
   line under it names the client and legislature shown. The legislature menu stays when a client's
   bills sit in one legislature.
5. **Loading in place.** `components/InPlace.tsx` gives a page the behavior `/bills` has: a link or
   form that loads the same page keeps the scroll position, only parts marked `data-in-place` dim, and
   the spinner shows by the control used. The Dashboard, both topic pages and Followed legislators use
   it. A new topic no longer tears down the results on screen. Where there is nothing to keep, the
   topic page and the count of new activity show the site's skeleton in their own shape.
6. **Rows.** The highlight is the row's exact box with 8 px corners. Every cell starts on one line, and
   the box, words, stage bar, menu and button in a row share that line's center within 1 px.

## Consequence

- `test/k1067-list-craft.test.tsx` measures these in a real browser: the dialog's place and focus, the
  opener's box before and after, the row's highlight and centers, the left edge, and the scroll
  position while a choice loads.
- Tests that pinned the in-row question, the inset highlight and the 256 px sidebar now pin the above.
