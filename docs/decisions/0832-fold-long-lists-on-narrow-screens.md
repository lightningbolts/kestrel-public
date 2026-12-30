# 0832 Fold long lists on narrow screens

## Context
On a phone, pages with several long tables ran to tens of thousands of pixels (public dashboards
49,778 px at 375 px). The site's native `<details>` "Show all" cannot hold some rows of a table,
and drawing a second copy of the later rows would add elements to pages that already have
thousands.

## Decision
At 900 px and narrower, a long list shows its first 10 rows and a "Show all" button
(`components/PhoneRows.tsx`). The workspace dashboard, which stacks a dozen lists, shows 3.
The later rows stay in the page; CSS hides them until the button is pressed. Wider screens,
print, and a browser without scripts show every row. Pagers and their page sizes do not change.

A list has one control for showing more: where it already has its own "show all" link (This week
past 60 rows), it gets no button, and following the link shows every row. A count printed with the
list matches the rows on screen, folded or open. Opening moves focus to the first newly shown row
or its link; closing leaves focus on the button and keeps it in view. An address that names a
hidden row opens the list and scrolls to it.

## Consequence
Each number still links to its bills, after one tap for rows past the first ones. Find-in-page
on a phone does not match a hidden row until the list is opened. A new long table needs
`PhoneRows` around it and `later()` on each row.
