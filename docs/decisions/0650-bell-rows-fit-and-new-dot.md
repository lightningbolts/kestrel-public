# 0650. Bell rows fit the panel, and "new" is a dot

## Context

K-600 (audit W24) gave the alert bell a one-line title under each alert and a filled yellow card for
an alert newer than the last open. On 2026-12-07 the owner found the panel broken: every row was a
yellow card, the text ran past the panel's right edge, and the list scrolled sideways into empty
yellow blocks. The list is a grid, and a grid track's default minimum is its longest unbroken line,
so the one-line title (`white-space: nowrap`) widened every row past the panel. The first open
marked every row new, because there was no earlier open to compare against.

## Decision

- The bell list's one column is `minmax(0, 1fr)` and each row has `min-width: 0`, so a long title
  ends in an ellipsis inside the panel. The panel's list never scrolls sideways.
- An alert newer than the last open carries the site's new-activity dot (the 7 px yellow `.dot`
  with its rim, the one mark that yellow means) before its date, with "New." for screen readers. No
  bell row is filled with the highlight yellow.
- A first open in a browser marks nothing new. Unread alerts still show the navy dot and bold text.

## Consequence

The panel reads as a plain list. The yellow stays the one "new since you last looked" signal, at
the size it has everywhere else on the site.
