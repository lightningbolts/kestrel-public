# 0126: Map modes and seat chart colors change on the client

## Context

Design spec section 5 says changing a map mode redraws only the map and its legend. The UI test of
2026-11-25 reported a mode change on `/dashboards` as a page navigation (F-29) and a color change on
the `/people` makeup chart as a reload (F-07). The national map already kept its mode, view, layer,
overlay, score, and chamber in React state, but two things were wrong:

- It wrote the address with `history.replaceState(history.state, ...)`. Next.js skips its router
  sync for a call that passes its own history state, so `useSearchParams` never saw the change, and
  every server-rendered link that carries the map's mode (the table's sort links) kept the mode the
  page opened with. A sort click then took the reader back to the old mode.
- The makeup chart's color switch was a link: each choice was a server round trip that re-read the
  directory and the chart, and its `#makeup` hash could move the page.

## Decision

- A view that changes on the client writes its choice into the address with
  `lib/liveQuery.ts` `replaceQuery`, which calls `history.replaceState(null, ...)` so Next.js syncs
  `useSearchParams`. No request goes to the server and the scroll position stays.
- A link elsewhere on the page that carries the same choice reads it from the live address:
  `QueryLink`, `LiveSegmented`, and `LiveHidden` in `components/QueryLink.tsx`, and `Pager`'s
  `keep` prop. Outside the router (scripts off, server tests) they are the server's own link.
- The map writes the address from an effect, not from inside a state updater. `lib/map/state.ts`
  `mapQuery` and `mapHref` are the one place that turns a map state into a query; the Districts and
  States links carry the full state, so they still work with scripts off.
- The makeup chart is a client component (`components/MakeupChart.tsx`) that holds the color and
  redraws the seat chart and its legend in place. Each color choice is still a link to the same
  view, for a modified click and for scripts off. The directory's filters, pager, chamber switch,
  and committee form keep the live color.
- `replaceState`, not `pushState`: a mode change is a view of the same page, so Back leaves the
  page rather than stepping through modes.

## Consequence

A mode or color change costs no server work. Any new server-rendered link on these pages that
carries a client-side choice must use the live helpers, or it will carry the value the page opened
with.
