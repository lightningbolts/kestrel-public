# 0674 A held toggle click is done only when its address arrives

- Date: 2026-12-08
- Task: K-676. Amends decision 0673 (K-675), which still holds except where this file says otherwise.

## Context

Decision 0673 counted a replayed view-switch click as started once the address became the held one
or once an RSC request for it began after the replay, and sent nothing more after that. Measured in
production after K-675 (owner's Chrome, `/w/<ws>/insights`, "Support" clicked about 1.3 s after
load at scrollY 7570): the place held and the page never reloaded in all 5 trials, but in 3 of 5 the
view never switched. In an instrumented run the replay at 3634 ms reached the window with
`defaultPrevented`, Next fetched `?lean=support` with RSC and got 200 at 3830 ms, and then there was
no `history.pushState`: the address never changed. The guard had seen the request, counted the
navigation as started, and let the click go.

Next's action queue (`next/dist/client/components/app-router-instance.js`, `dispatchAction`) marks a
pending navigation `discarded` when another `ACTION_NAVIGATE` or `ACTION_RESTORE` is dispatched while
it is pending. A discarded navigation still finishes its fetch but never commits. During startup a
navigation can be dropped this way. An RSC request for the address is therefore not proof that the
navigation will commit.

## Decision

- **Only the address confirms.** A held click (replayed, or pushed through the router) is done when
  the address (path and query, `_rsc` and hash aside, query order ignored) becomes the held one.
- **The fetch wrapper records more.** For each RSC request (prefetches aside) the head script notes
  when it began and when it settled: when the `fetch` promise resolved (headers in) or rejected. It
  never reads the body.
- **When to ask again.** While the address has not arrived, the guard calls the router's push
  (`router.push(href, { scroll: false })`) when no RSC request for the address began within 400 ms
  of the last send (as in 0673), or when one that began after the last send settled at least
  1500 ms ago (`TOGGLE_STALL_MS`). While such a request is in flight it never asks again, so a slow
  server does not cause repeat sends. One click is sent at most 6 times (`TOGGLE_SENDS`, the replay
  or first push included).
- **A third address ends it.** If the address changes to one that is neither the held one nor the one
  at the click (a server redirect, or the reader navigated elsewhere), the guard lets go and sends
  nothing more.
- **The 10 s fallback.** The page load (`location.assign`) happens only when the address never
  arrived and no RSC request for it is in flight; while one is, the guard checks again every 400 ms.
  It never follows an arrived address.
- **The scroll hold** is unchanged: from the replay until 1.5 s after the address arrives, retries
  included.

## Consequence

A replay that Next discards after fetching its page is sent again about 1.5 s after the response
arrived, and the view switches in place with the window held. The 1.5 s is counted from the
response's headers, not its end: a page whose RSC body streams for longer than that before the
router commits it can get one extra push, which Next treats as a new navigation to the same address
(it discards the first). A request that never settles keeps the guard waiting, and keeps the 10 s
page load from firing, until the browser gives up on it.
