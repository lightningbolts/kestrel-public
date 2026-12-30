# 0201 Page skeletons at each page's width and shape, with a gentle shimmer

- Date: 2026-11-27
- Task: K-161

## Context

The owner reviewed the live site and asked that loading pages "should be dynamic and also the same width as the content that it's serving", and that "loading containers should be more dynamic for better ux (slight shimmering smooth)".

Before this change:

- `PageLoading` (decision 0068) showed a skeleton only for the ten public index pages in `SKELETON_PATHS`. Detail pages (a bill, a person, a vote, a committee, a dashboard scope) showed the old page until the new one arrived.
- The skeleton was one shape for every page: a crumb, a title, and eight rows in a box. Only the home page had its own (decision 0153).
- Its width came from `SKELETON_WIDTHS`, a second hand-kept table beside each page's `<PageShell width>`. Your legislators is narrow before the reader picks districts and wide after, which no static table can know.
- The design spec said "no shimmer", because nothing animated on load.
- The workspace's five `loading.tsx` files all drew the same wide skeleton, and its detail pages had none.

## Decision

- **One table of widths.** `apps/web/lib/page-widths.ts` names every page that is not wide (`/bot`, `/find`, `/reps`, `/w`). Those pages pass `width={PAGE_WIDTHS["/route"]}` to `PageShell`, and the skeleton for the same route reads the same entry. A test fails on a literal `width="..."` on any `PageShell`, so a second table cannot grow back.
- **A width learned from the page.** After each page renders, `PageLoading` notes the width class of its `<main>` for that path. A later skeleton for the same path in the same tab uses it, so Your legislators shows a wide skeleton once the reader has districts.
- **A skeleton for every page, in its shape.** `SKELETON_ROUTES` in `lib/page-loading.ts` maps every public route and every route inside a workspace, in Next.js's own spelling (`/bills/[state]/[session]/[id]`), to one of eleven shapes drawn by `components/PageSkeleton.tsx`: home, list, search, chart, sections, detail, roster, profile, vote, prose, and form. Every shape starts with the page head as it renders: the Back button and breadcrumbs, the title, and the metadata line. The shapes were drawn against the live pages: the bills search box, the people and dashboard charts, a bill's titled boxes beside its aside, a committee's roster, a person's photo and buttons, and a roll call's result box over the seat chart. A test fails if a route in the table is not a real page, or if a public or workspace page has no entry.
- **Detail pages get the client-side skeleton.** It never touches the HTTP status, since a direct load still has no `loading.tsx` and arrives whole. A page that calls `notFound()` or redirects shows its not-found page or its new address, and the skeleton clears. To clear on a redirect back to the current path as well, the skeleton now clears when the router commits anything: it holds while the layout's `children` are the ones on screen when the click came, instead of watching only the path.
- **The side panel keeps its clicks.** The panel prevents a plain click on a person, committee, or bill link in the capture phase and opens a summary, so the page stays. `PageLoading` checks `panelPath()` from `lib/panel.ts` and skips those clicks, or the skeleton would cover the page under an open panel.
- **The workspace.** The workspace layout wraps its pages in `<PageLoading scope="workspace">`, which shows skeletons only for routes under `/w/[ws]`. The public layout's `PageLoading` shows them only for public routes, because a link from one layout to the other loads a new frame that the old one cannot draw. The five workspace `loading.tsx` files stay on the routes that never 404 (decision 0034) and draw `<RouteSkeleton route="...">` from the same table.
- **The workspace's held height.** In the workspace the page sits in a content column (`.view`), and sticky positioning keeps the skeleton in view only inside its parent. So `PageLoading` holds the old page's height on that column as well as on the body. Without it, a reader who opened a roll call from far down the activity feed would see a blank window.
- **The shimmer.** `.sk` blocks, table-row bars, and the map box carry a linear gradient from `--sunk` to a band mixed 55% toward `--line` and back, at 200% width with `background-attachment: fixed`, animated across the window over 2.4 seconds, ease-in-out, forever. Mixing toward `--line` darkens the band a little in the light theme and lightens it a little in the dark one, so it stays faint in both. Because the background is fixed to the window, one band sweeps every block together instead of each block flashing on its own. Under `prefers-reduced-motion: reduce` the animation is off and the blocks are flat `--sunk`, on top of the global rule that already stops animations. This overrides the design spec's "no shimmer" at the owner's request, and the spec's "Loading" paragraph now says so.

Checked in the browser on a local build of this branch:

- At 1,024 px, a skeleton for each of `/bills`, `/people`, `/hearings`, `/votes`, `/executive-orders`, `/dashboards`, `/dashboards/wa`, `/civic`, `/compare`, `/for-organizations` drew 1,024 px wide, and each page drew 1,020 px in a frame with a scrollbar. `/reps`, `/find`, and `/bot` drew 820 px, skeleton and page alike.
- At 375 px, every one of those skeletons and pages drew 375 px wide, with no sideways scroll; the bill and person skeletons stack the aside under the main column as the pages do.
- A click from Hearings to Bills showed the skeleton 14 ms after the click and the page 143 ms after. A click on a person link opened the side panel with no skeleton. A move to a missing roll call showed the skeleton, then the not-found page, with the skeleton gone and the held height released.
- The shimmer moved in light and dark themes.

## Consequence

- A new page needs an entry in `SKELETON_ROUTES`, and a new narrow page an entry in `lib/page-widths.ts`; the tests name the missing route.
- The "never 404s" check on skeleton paths from decision 0068 is gone, since the client-side skeleton never sets a status. `test/loading-boundaries.test.ts` still keeps `loading.tsx` files off routes that can 404.
- The skeleton animates for as long as a page takes to load. It costs one composited background animation and stops under reduced motion.
- The workspace skeletons were checked by tests and a type check, not in the browser, because the local build has no signed-in session.
