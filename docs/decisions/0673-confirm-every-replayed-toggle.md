# 0673 A replayed view switch is confirmed, retried through the router, and keeps the place

- Date: 2026-12-08
- Task: K-675. Amends decision 0672 (K-673), which still holds except where this file says otherwise.

## Context

Decision 0672 replays a view-switch click held before hydration once React has hydrated the link,
and lets the link's own handler (next/link) take it. Measured in production on `/w/<ws>/insights`,
the replay usually navigated in place about a second later. But a replay at 2.4 s after load was
taken by next/link (it called `preventDefault`) while the router never navigated: no `pushState`,
the address unchanged 9 s later. The guard had already let go, so the click was lost; in another run
the 10 s fallback then loaded the whole page. Next's app router can be hydrated enough for the link
to take a click before it can act on one. One earlier run navigated in place but moved the window
from 7573 to 0.

## Decision

- **A replay counts only once a navigation has started.** That is when the address (path and
  query) becomes the held one, or when an RSC request for it begins after the replay. The head
  script wraps `window.fetch` before Next loads and notes each request with the `_rsc` parameter or
  the `RSC: 1` header, keyed by path and query without `_rsc` (query order ignored). A request
  marked `Next-Router-Prefetch` or `Next-Router-Segment-Prefetch` is a prefetch, not a navigation,
  and does not count.
- **Retry through the router.** If nothing has started 400 ms after a replay or a push, the guard
  calls the push `ToggleGuard` hands it (`router.push(href, { scroll: false })`), and again every
  400 ms while nothing has started, until 10 s after the click. Once a navigation has started,
  nothing more is sent for that click. A click on another link, or a new held click, ends the
  retries.
- **The fallback only when nothing started.** The 10 s page load (`location.assign`) happens only
  when no navigation started for the click; it never follows a soft navigation.
- **Hold the place in the guard.** The scroll position is recorded when the click is held. From
  the replay (or push) until 1.5 s after the address arrives, a move of the window is put back at
  once with `scrollTo({ top, behavior: "instant" })` unless the reader has used the wheel, touched
  and moved, pressed a key, or pressed a pointer since the click. When the page is too short to be
  scrolled there, the guard adds the room it lacks under the footer through the `--pager-hold`
  variable (decision 0526) and gives it back as the reader scrolls up after the hold. `pagerHold.ts`
  now reads the room back from the variable, so the two never disagree. A pager link is excluded:
  the pager's own hold (K-474) moves the window on purpose to keep its row under the pointer.
- **GET forms.** A held marked GET form records the address it would load (its action and its
  fields, with the submitter). A replay that the form's handler takes is confirmed and retried
  through the router with that address, and the place is held the same way. A replay that nothing
  took is the browser's own submit, as before.

## Consequence

An early view-switch click is not lost when next/link takes it before the router can act: it
navigates in place, once, within about 400 ms of the router being ready, and the window stays put.
A navigation served from the prefetch cache makes no request, so it counts only when its address
arrives; if that takes more than 400 ms the guard pushes the same address once more, which the
router treats as the same navigation. For 1.5 s after a held click's address arrives, a scroll made
by script (not by the reader) is undone; the K-673 browser test waits that out before it scrolls by
script. The fetch wrapper adds one URL parse per request.
