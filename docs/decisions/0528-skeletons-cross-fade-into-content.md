# 0528 Skeletons cross-fade into their content

- Date: 2026-12-04
- Task: K-476. Adds to decisions 0068, 0201, and 0464; revises 0068's "shows the skeleton at once".

## Context

The owner asked that every page load its content smoothly after the loading skeleton. Until now the
swap was a cut: the skeleton's last frame, then the page at full opacity in the next. On the live
site a bill opened from /bills showed its skeleton for 2 s and then the page in one frame. The same
cut happened in the side panel and the alert bell. PageLoading also showed its skeleton at once on
every click, so a page that arrived within a frame or two flashed a skeleton first.

The places a skeleton gives way to content:

- PageLoading (`components/PageLoading.tsx`), on a click in the public site or a workspace;
- the five workspace `loading.tsx` files (home, drafts, insights, reports, settings), both streamed
  in the first HTML and shown by the router on a click;
- the side panel's loading lines (`components/SidePanel.tsx`) and the alert bell's
  "Loading alerts..." line (`components/AlertBell.tsx`).

There are no other ones: the two `Suspense` boundaries in the app (`BackLink`, `SidePanel`) wrap
watchers that render nothing, and the app has no `next/dynamic` loader. The maps' "Loading map"
line sits over the map canvas while MapLibre draws, which is a different kind of wait; it is left as
it is.

## Decision

1. **One mechanism, in one script.** `lib/reveal.ts` holds `REVEAL_SCRIPT`, which the root layout
   runs in `<head>`, and `app/styles/reveal.css` holds the two animations. Every skeleton is an
   element with `data-skeleton`. It is armed once: by the script as the HTML parser adds it (a
   streamed `loading.tsx`, before React hydrates), or by its React ref (`useRevealRef` and
   `SkeletonRoot` in `components/Reveal.tsx`). An armed skeleton records where it is on screen each
   frame.
2. **A cross-fade, not a cut.** When an armed skeleton leaves after being painted, the elements that
   took its place in the same parent get `k-reveal-in` (opacity 0 to 1, rising 3 px, 220 ms on
   `cubic-bezier(0.32, 0.72, 0, 1)`). The slice of the skeleton that was in the window is put back
   at the same place on screen, out of the page's flow and clipped to the window, with
   `k-reveal-out` (opacity 1 to 0 over the same 220 ms), and removed when it ends. It is
   `aria-hidden`, `inert`, and takes no clicks. A skeleton that was never painted (its content came
   first, or the tab was hidden) leaves with no fade. A skeleton replaced by another skeleton
   (PageLoading's, then the router's `loading.tsx`) hands over without a fade.
3. **The ghost goes back into the skeleton's own parent** when React drew the skeleton, so the
   ancestor rules that shaped it still apply. A skeleton streamed before hydration puts its ghost at
   the end of `<body>`, which React 19's hydration skips, so hydration never meets a node it did not
   render.
4. **Instant stays instant.** PageLoading now waits `SHOW_DELAY_MS` (100 ms) before it shows a
   skeleton. If the router commits the new page first (it changes the address when it does), no
   skeleton shows and the page swaps in at once. Back and Forward cancel the wait. A pager, a
   filter, a sort, or a live refresh shows no skeleton (lib/page-loading.ts's `skeletonTarget`
   returns null for the same path), so it has nothing to fade from; decision 0526's pager stays put.
5. **Reduced motion** turns both animations off in CSS, and the script makes no ghost.
6. **The test** (`apps/web/test/k476-smooth-reveal.test.tsx`) checks that every `loading.tsx` is a
   `RouteSkeleton`, every page skeleton's root is the armed `SkeletonRoot`, every `Suspense` either
   draws a skeleton or wraps a watcher that returns null, every in-page placeholder with
   `data-skeleton` carries the ref, the CSS timing, curve, travel, and reduced-motion override, the
   show delay, and that each route's skeleton keeps its page's width class.

## Consequence

- A slow page now reads as one motion: the skeleton dims as the page comes up in the same place. A
  page that arrives within 100 ms of the click replaces the old one with no skeleton at all.
- The old page stays on screen, with its link's pending mark, for up to 100 ms after a click.
- A new placeholder anywhere must carry `data-skeleton` and `ref={useRevealRef()}`, or the test
  fails.
- The content's fade adds a 3 px `translate` for 220 ms; during it a `position: fixed` element
  inside `<main>` would be placed against `<main>`. None is open while a page arrives.
