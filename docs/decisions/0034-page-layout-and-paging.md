# 0034 Page widths, spacing, paging, and loading

- Date: 2026-11-21
- Task: K-28

## Context

The design spec fixed the main column (1,240 px, 28 px padding, 40 px between sections), but it had no rules for narrower pages, gaps inside a section, long lists, or loading. The pages filled those gaps on their own:

- Six page widths were in use: 1,240, 1,040, 820, 760, 720, and 440 px.
- About 100 static inline styles set margins, padding, and widths. Box padding was 16 px on some pages and 20 px on others, and aside headings sat 28 px apart.
- Lists stopped without saying so. Public bills stopped at 50 rows, a person's sponsored bills at 25, the activity feed at 100 events, and hearings at 300 rows over 14 days. Workspace tables showed every row at once.
- No route had a loading state, so a slow query left the old page on screen with no sign of progress.

## Decision

- **Widths and spacing.** Design spec section 4 now names three widths (wide 1,240, reading 820, form 480) and one spacing scale (4, 8, 12, 16, 24, 40 px; box padding 20 px).
  - `PageShell` renders the frame, and named classes in `globals.css` replace the inline styles.
  - An inline style stays only where its value comes from data, such as a vote bar's width.
- **Keyset paging for lists that can grow without bound.** Public bills, a person's bills, and the activity feed page by the id of the last row shown, not by offset.
  - The Open States backfill (K-03) brings every state's bills across many sessions. A deep offset would scan every row before it, and a total count on every search would cost as much as the search, so these pagers show "Next" and "First" without a total.
  - Bill lists share one order, `coalesce(last_action_on, '-infinity') desc, identifier, id`. It sorts like `desc nulls last`, and the id makes it total, so one comparison serves as the cursor.
  - The session vote grid already paged this way (K-10). It now uses the shared `Pager`.
- **Page numbers for workspace bill tables.** A team tracks hundreds of bills, not millions, the board view needs every row, and the page head shows the total. These tables load every row (as before) and show 100 at a time. That keeps the page readable but does not make the query cheaper.
- **Hearings page by week.** The first page runs from now to local midnight seven days out, and each later page is seven whole local days, so pages meet with no gap or overlap.
- **Loading.** A `loading.tsx` shows a static skeleton inside the layout. Next.js also prefetches this shell for dynamic routes, so following a link shows the frame at once.
  - A skeleton lets Next.js send headers before the page finishes. A page that then calls `notFound()` answers HTTP 200, not 404, so a removed bill's old link would look like a live page to search engines and link checkers.
  - Skeletons therefore sit only on routes that never call `notFound()` or `redirect()`: the home pages, the bill, dashboard, and legislator indexes, hearings, find, civic tools, and the workspace home, drafts, insights, reports, and settings. Index pages that share a folder with a detail route live in a route group (`bills/(index)/`) so the skeleton does not cover the detail route.
  - Detail pages (a bill, a person, a vote, a list) have no skeleton and keep a real 404. `test/loading-boundaries.test.ts` fails if a skeleton covers a page that calls `notFound()` or `redirect()`.
- **No page caching in this task.**
  - Every public page reads the district cookie or the rate limiter, so it renders per request.
  - The OpenNext build has no incremental cache configured (`open-next.config.ts` is the default), so `revalidate` would not persist on Workers.
  - Hyperdrive query caching stays off (decision 0031).

## Consequence

- New pages use `PageShell` and the named spacing classes, and the design spec's review checklist now checks for both.
- Faster first loads for shared public data (dashboards, the home page's weekly panels) need an R2 incremental cache for OpenNext and a split between cookie-dependent and shared parts of each page. That needs a new R2 bucket and a binding in `wrangler.jsonc`. It is left for a later task, and the owner should approve the bucket.
- The public navigation still has seven items, while design spec section 9 lists five (it has no Dashboards or Civic tools). That mismatch is out of scope here and still needs a spec decision.
