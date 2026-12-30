# 0068 Public pages arrive whole; the skeleton moves to the client

- Date: 2026-11-22
- Task: K-57

## Context

Decision 0034 put a `loading.tsx` skeleton on the public index pages (home, bills, people, legislators, hearings, dashboards, find, civic tools). A `loading.tsx` is a Suspense boundary, so on a direct load Next.js streams the skeleton first and sends the finished page later in a hidden `<div id="S:n">` at the end of the body, with an inline script that swaps it in. With scripts off the swap never runs, and the reader sees the skeleton forever.

Checked against a production build (`next build`, `next start`, a desktop Chrome user agent) before this change:

| Page | First thing in `main` | Finished page |
| --- | --- | --- |
| `/bills?state=wa` | the skeleton (`aria-busy="true"`) | 35 Washington rows in 2 hidden `S:` divs after the footer |
| `/people?leg=wa` | the skeleton | 4 hidden `S:` divs |
| `/hearings` | the skeleton | hidden |

Search engine crawlers got the same skeleton. Decision 0067 made the filter menus work without scripts, which is no help while the list under them never appears.

Options weighed:

- **A `<noscript>` style that hides the skeleton and shows the `S:` divs.** The finished segments sit after the footer, nested segments arrive as `<template id="P:n">` holes filled from later divs, and their order depends on which read finishes first. CSS cannot put them back in place reliably.
- **Make Next.js wait for the whole page for every reader.** Next.js 15.5 waits only for bots and only with partial prerendering on (`shouldWaitOnAllReady = isHtmlBot && isRoutePPREnabled`). There is no setting for ordinary browsers.
- **A middleware rewrite of document requests to a copy of each route with no `loading.tsx`.** The copy has a different segment tree, so the first client navigation from it remounts the whole page and shows the skeleton on a filter change, against design spec section 2.
- **Drop the public `loading.tsx` files and show the skeleton from the client.** Chosen.

## Decision

- **No `loading.tsx` under `app/(public)`.** A direct load (a reader with or without scripts, a crawler, a link checker) gets the whole page in the first response, in the normal layout. The time to the first byte is the page's own read time, which decision 0062's stale-while-revalidate cache keeps at 40 to 250 ms for most views. Workspace routes keep their `loading.tsx`, since the workspace needs scripts already.
- **`components/PageLoading.tsx` shows the skeleton for scripted readers.** The public layout wraps its pages in it.
  - A plain click on a link that Next.js handles (its `<Link>` prevents the click), to a page in `SKELETON_PATHS` (`lib/page-loading.ts`) other than the current one, replaces the page with `<PageSkeleton/>` at once. The keyboard's G shortcuts call `showPageLoading()` before `router.push()`.
  - The skeleton clears in the same render that shows the new page (when `usePathname()` changes), and on Back or Forward, which the router serves from its cache.
  - `SKELETON_PATHS` is the list of pages that had a `loading.tsx`. Detail pages (a bill, a person, a vote, a committee) still show no skeleton, per the design spec, and side-panel links never reach it because the panel handles detail pages only.
  - A change to the current page's query (a filter, a pager, a sort, a chart toggle) shows no skeleton: design spec section 2 has a list or filter change redraw only its panel, and the filters already keep the old list on screen in a transition.
- **The old page's height is held until the new page commits.** The skeleton is shorter than most pages, and the browser records the old page's scroll position for Back only when the router commits the new page. Without a hold, the shorter document clamps that position, and Back returns a reader who left from the bottom of the home page near the top. So the click sets the body's `min-height` to the old document's height and marks `<html data-page-loading>`, `globals.css` makes the skeleton `position: sticky; top: 0` so it shows where the reader is, and the hold is released in an effect after the new page commits. Checked on a production build: from the home page scrolled to 459 px, a Washington bills link showed the skeleton at the top of the window, the bills page opened at the top, and Back returned to 459 px (32 px before the hold).
- **The old page is unmounted, not hidden.** React's `<Activity>` could keep it mounted for a navigation that fails, but the React build that Next.js 15 bundles does not export it. A failed client navigation becomes a full page load in Next.js, so nothing returns to the old page.
- **Tests.** `test/page-loading.test.tsx` fails if a `loading.tsx` comes back under `app/(public)`, if the layout stops wrapping pages in `PageLoading`, if the server renders the skeleton, or if a path in `SKELETON_PATHS` is not a public page or can 404 or redirect. `test/loading-boundaries.test.ts` is unchanged and still covers the workspace boundaries.

Checked against a production build after the change: `/bills?state=wa`, `/people?leg=wa`, `/hearings`, `/`, `/dashboards`, `/reps`, `/find`, and `/civic` answer 200 with no `aria-busy` and no hidden `S:` div. In a sandboxed frame with scripts off, `/bills?state=wa` shows its 35 Washington rows and `/people?leg=wa` its legislators, in the 1,240 px frame with the footer after them. With scripts on, a click from Hearings to People showed the skeleton 2 ms after the click and the page at 158 ms, with no frame of the old page between; G then H showed it at 4 ms.

## Consequence

- Next.js no longer prefetches a skeleton shell for these routes, so the skeleton now depends on the click handler. A client navigation started some other way (a new `router.push()` to an index page) shows no skeleton unless it calls `showPageLoading()` first.
- A pager or filter link on an index page keeps the old page on screen until the new one arrives, as the filter menus already did. Before, a pager link showed the full skeleton.
- Because index pages no longer stream, a future index page could call `notFound()` and still answer 404. The skeleton list in `lib/page-loading.ts` must still name only pages that never do, and the test checks it.
