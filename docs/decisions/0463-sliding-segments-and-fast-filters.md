# 0463 Sliding segmented indicator and filters that answer at once

## Context

The owner asked on 2026-12-03 (K-405) for two things:

1. Every segmented or toggle control should move its selected look with a smooth slide, "kinda
   like Apple", not change it in one frame.
2. Filtering bills by chamber felt slow. Everything on the site should answer in at most 1 s,
   preferably 0.5 s. The server answers `/bills?chamber=upper` in 0.3 to 0.6 s (curl, production),
   so the question was what the client adds.

### Measurements before the change

A local production build (`next build` and `next start` on the archbox) on a local database with
3,000 Washington bills, driven by headless Chrome over the DevTools protocol. Times are from the
click to each mark, five runs per page, median shown. The local server answers in 10 to 40 ms, so
the second set adds 400 ms of network latency and a 4x CPU slowdown to stand in for production.

| Page, control | Setting | Segment current | List dimmed | New list painted | RSC requests per click |
| --- | --- | --- | --- | --- | --- |
| `/bills`, Chamber | local | 23 ms | 2 ms | 23 ms | 2 |
| `/bills`, Chamber | +400 ms, 4x CPU | 451 ms | 4 ms | 451 ms | 1 in the window, 1 after |
| `/people`, Party | local | 2 ms | 2 ms | 41 ms | 2 |
| `/people`, Party | +400 ms, 4x CPU | 4 ms | 4 ms | 417 ms | 2 |

What the numbers say:

- The client adds little: the new list paints 25 ms after its RSC response arrives on `/bills` and
  about 15 ms on `/people`, even at 4x CPU. There is no skeleton: the bill and people lists already
  dim in a transition (decision 0390), and PageLoading skips a change of query on the same path.
- On `/bills` the chamber segment showed nothing until the response came: the clicked segment
  became current only with the new page, so for the whole server time the control looked as if
  the click had not landed. That, not render time, is the slowness the reader feels.
- Each click also sent a second request: a prefetch of a segment link whose address the click had
  just changed (`/people?party=dem` fetched twice, `/bills` prefetched after a chamber change). On
  the Workers host each prefetch is one more server render competing with the navigation.
- The workspace folder (home and list pages) could not be measured locally, since it needs a
  Click's Auth session. Read from the code: its view switch is a plain link and its chamber menu a
  `next/form`; both navigate in a transition, but nothing on the page shows that a change is
  loading, and the view segment changed only when the page arrived.

### Measurements after the change

Same build settings, same runs.

| Page, control | Setting | Segment current | List dimmed | New list painted | RSC requests per click |
| --- | --- | --- | --- | --- | --- |
| `/bills`, Chamber | local | 5 ms | 5 ms | 23 ms | 1 |
| `/bills`, Chamber | +400 ms, 4x CPU | 6 ms | 6 ms | 451 ms | 1 |
| `/people`, Party | +400 ms, 4x CPU | 5 ms | 5 ms | 420 ms | 1, plus the site header's People link after the paint |

Click to the new list is now the server's own time plus about 25 ms, well under the 0.5 s budget
beyond the response. The control answers within one frame, and the old list dims at once.

## Decision

1. **One thumb for every segmented control** (`components/SegThumb.tsx`). Every `.seg` track puts
   `<SegThumb />` first: `Segmented` for link segments, and each button group with `aria-pressed`
   (Open bills in, Color scheme, the diff layout, the editor view, the two workspace maps). The
   thumb is absolutely placed, so it takes no grid cell and nothing shifts. It moves with
   `transform` and resizes with `width` and `height` over 280 ms on
   `cubic-bezier(0.32, 0.72, 0, 1)`, a soft iOS-like ease.
   - First paint: the server's HTML keeps today's look (the selected segment draws its own raised
     background), so it is right with scripts off and before hydration. A layout effect places the
     thumb on that segment before the browser paints, then sets `data-thumb` on the track, which
     hands the raised look to the thumb. Nothing slides in on load.
   - Only a change the reader makes in the control (a click or a key within the last second)
     slides. A change from elsewhere (Back, a cookie read after load, as Open bills in and Color
     scheme do) and any resize or font load move the thumb at once.
   - Under `prefers-reduced-motion: reduce` the thumb has no transition.
2. **A click marks its segment current at once.** `Segmented` keeps the clicked value while the
   caller's `current` is still what it was at the click; once `current` changes (the new page, or
   Back), it decides again. So the thumb slides on the click, not on the server's answer.
3. **No prefetch where the click fetches.** A segment that navigates through `onNavigate` or a
   NavArea, and the Clear filters links of the bill and people lists, are not prefetched. The click
   fetches the page itself; dynamic pages are never reused from the prefetch cache, so a prefetch
   only doubled the server's work.
4. **NavArea for the workspace folder toolbar** (`components/NavArea.tsx`). The toolbar's segments
   and its GET form (the chamber and sort menus, which submit on change) go to the new address in
   one transition that keeps the scroll position; the toolbar carries `data-pending` until the
   page arrives, and `workspace.css` dims everything after it (the folder), as the public lists do.
   The form's submit is taken in the capture phase, so `next/form` does not navigate a second time.
   With scripts off the links and the form work as before.

## Consequence

- Every segmented control looks the same at rest as before; the selected look now slides between
  segments. A new segmented control gets the slide by putting `<SegThumb />` first in its `.seg`;
  `test/k405-segmented.test.tsx` fails on a `.seg` group without it.
- The chamber, party, status and view switches answer in one frame wherever they are. What is left
  of the wait is the server's own response, which this task does not change.
- The `.k-seg` rules in `globals.css` have no users; they are left for the stylesheet owner.
