# 0526: The pager holds its place

## Context

On 2026-12-04, the owner found that the member roll-call pager ("Newest roll calls / Show older roll calls") moved between pages. They set a rule: a reader must be able to click the previous and next buttons quickly without the viewport or any component moving at all. K-452 (decision 0508) had already kept disabled links in place and made some pagers stop scrolling, but four things still moved the pager:

- The rows above the pager change height from page to page (long titles wrap), so a bottom pager moved up or down.
- A shorter last page shrank the document, which pulled the pager up.
- Page lists used `scroll` (the default) or `#votes` / `#bills` anchors, which jump the page.
- The numbered window changed length (`1 2 … 9` and `1 … 4 5 6 … 9`), so Previous and Next slid sideways. On a phone, "Page 2 of 9" changed the links' widths. A long summary could wrap the links to a new row.

## Decision

- **No pager link scrolls.** `PagerLink` always passes `scroll={false}`. `Pager` no longer has a `scroll` choice, and no pager link carries a `#` anchor.
- **The row of links goes back where it was clicked.** On a click, `lib/pagerHold.ts` records the row's position on screen and the document's height. `PagerHold`, inside the row, runs a layout effect when the new page renders, before paint. It scrolls by however far the row moved, so the row sits exactly where it was clicked.
- **The page can't get shorter under the pager.** When the new page is shorter, `body` keeps the old page's height until the pager leaves the page.
- **The numbered window always has 7 slots past 7 pages:** `1 2 3 4 5 … N`, `1 … c-1 c c+1 … N`, or `1 … N-4 … N`. Up to 7 pages, it lists every page. Each slot is as wide as the last page's number (`--pager-digits`). On a phone, "Page N of M" keeps the width of the longest it can read (`--pager-count`), and the links share the width in equal parts (`flex: 1 1 0`).
- **The pager is a grid:** the summary wraps inside `minmax(0, 1fr)`, and the links stay on one row in their own column, top-aligned.

## Consequence

Paging is steady under the pointer on every list, public and workspace. All of them draw through `Pager`.

- After a short last page, the page can keep blank space below the list until the reader leaves it.
- Two older tests changed in their own commit: the window length in K-452, and the main-list pager no longer scrolling in K-198. `test/k474-pager-holds-place.test.tsx` covers the rest.

## Follow-up: quick clicks are queued (2026-12-04)

In production the row held still under rapid clicks, but three quick clicks on Older moved one page. The second and third clicks landed before the next page arrived, so they repeated the same link and the router ignored them. A click on the same pager while its page is on its way (up to 4 s) is now queued by its slot: Next, Previous, or a page number. Once the new page is in place, the click is replayed on the new link in that slot. A slot that is disabled on the new page ends the queue. Three clicks move three pages. `test/k474-pager-queues-clicks.test.ts` covers it.
