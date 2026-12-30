# 0672 A view switch waits for its own hydration, not the root's

- Date: 2026-12-08
- Task: K-673 (assigned as K-671; that number is held by open pull request #731). Amends decision 0657 (K-645), which still holds except where this file says otherwise.

## Context

Decision 0657 added a `<head>` guard that holds a toggle clicked before hydration and replays it
afterwards. It used one signal for "hydrated": `ToggleGuard`, last in the root layout, set
`data-hydrated` in its effect. The owner still saw a reload in production: on `/w/<ws>/insights`,
"Support" on Pipeline over time, clicked before the page was interactive, took the window from
scrollY 7570 to 0. The same happened on the district maps and the workspace chamber maps.

React hydrates in pieces. The root layout's effects run once the shell hydrates, but a page's
content sits in a Suspense boundary (a `loading.tsx`, a streamed section, or a lazy MapLibre bundle)
and hydrates later, sometimes seconds later. Between the two, the guard was off and the content's
links were still the server's plain `<a>`: a click was a full page load. The guard's own replay had
the same flaw, because `el.click()` on a link that React had not hydrated is also a page load.
`apps/web/test/k673-prehydration-browser.test.ts` shows both with the real React 19 in Chrome.

## Decision

- **Per element.** The guard holds a plain click on a view-switch link until React has hydrated
  that link. React puts its props on every DOM element it hydrates (`__reactProps$…`), so the
  guard checks for that key. `data-hydrated` remains only as "the root has hydrated and the
  router is ready".
- **What a view-switch link is.** A link marked `data-toggle` or `data-keep-scroll` (decision 0657),
  or `data-hold-nav` (new, for hand-made links and rows); or any link inside `nav.seg`,
  `nav.pager`, or an element marked `data-hold-nav`. A plain click means button 0, no modifier
  key, no `target` other than `_self`, no `download`, the same origin, and not just a `#fragment`
  on this page. `VIEW_SWITCH_SELECTOR` in `lib/toggleGuard.ts` names the same set for other code.
- **Replay.** Once the root has hydrated, the guard looks at the held link every 30 ms. When
  React has hydrated the link, the guard clicks it again, so its own handler takes it (Segmented
  with `scroll={false}`, PagerLink holding the pager). If the link has left the document,
  `ToggleGuard` gives the guard `router.push(href, { scroll: false })`.
- **Safety net.** A listener on the window, in the bubble phase, stops a plain click on a
  view-switch link that nothing prevented. That would otherwise be a page load: React has drawn
  the element but not committed it, or no handler takes the link. The click is held like the
  others. After three such misses the address goes through the router instead.
- **One click.** Only the latest click is kept, as in decision 0657, not one per control. A
  later click's address was drawn by the server without the earlier choice, so replaying both
  would end on an address that drops the first.
- **Feedback.** A held link is marked `aria-busy`. A held segment is marked `aria-current` at
  once, so the server's segmented control shows the choice. React does not correct attributes
  while it hydrates, and the replay or the next page sets them right.
- **Fallback.** If nothing has taken the click 10 s after it was made, the guard turns off and
  calls `location.assign(href)`, recording the place for the K-644 script first. A held GET form
  is submitted natively. With scripts off, every link is a plain link (decision 0067).
- **No skeleton on a view switch.** `PageLoading` skips any click inside `VIEW_SWITCH_SELECTOR`.
  The district map's Chamber switch opens a sibling page, and before this change it showed the
  `dash-map` skeleton after 100 ms; now the page stays until the next one arrives. A `loading.tsx`
  boundary does not come back on a same-page query change after hydration: Next.js 15.5 keys a
  segment's boundary by `createRouterCacheKey(segment, true)`, without the search params
  (`next/dist/client/components/layout-router.js`), and the router navigates in a transition, so
  React keeps the page on screen. So no `prefetch={false}` change was needed. Before this change,
  the skeleton a reader saw on such a switch came from the full page load of a click made before
  hydration, which the guard now holds.

### Covered view switches

Already covered by `nav.seg`, `nav.pager`, `data-toggle`, or `data-keep-scroll` (no change needed):
every `Segmented` and `LiveSegmented` (KestrelMap's Chamber, Map view, Scale, and Score range
toolbar; FolderToolbar; VoteDetail; VoteRecord; MakeupChart; FloorVotePanel; the Bill, Hearing,
and People filters; history; LawViews; BillConnections; InsightTeam; the insights Pipeline
over time switch; the district map's Chamber switch); every `PagerLink` in `Pager` (including
VersionDiff); `MenuSelect` and `BillTypeMenu`; NationalMap's sort headers; VoteDetail's
SwitchLink; the `data-keep-scroll` links in VoteRecord, VoteGridTable, and FolderBody; and the
clear-filter links in BillFilters, HearingFilters, OrderFilters, and PeopleFilters. DistrictTable
has no sort links. BillTypeSwitch, LegislatureSwitch, and the other `<Form data-keep-scroll>`
menus are held by the form path.

Marked `data-hold-nav` by this decision:

- `components/Tabs.tsx`: the tab list (`?tab=`, raw links with their own handler).
- `components/BillConnections.tsx`: "My positions".
- `components/LawViews.tsx`: "My bills".
- `components/InsightAttention.tsx`: "Show all N rows".
- `app/(public)/dashboards/(index)/page.tsx`: "More columns" and "Fewer columns".
- `app/(public)/people/(index)/page.tsx`: "Clear filters" and "Search former members too".
- `app/(public)/people/[id]/page.tsx`: "Back to the latest bills".
- `app/(public)/bills/(index)/page.tsx`: "Back to the first page".
- `app/(public)/hearings/page.tsx`: "See past hearings".
- `app/(public)/executive-orders/page.tsx`: the issuer links, "Clear filters", and "See all
  executive orders".
- `app/w/[ws]/history/page.tsx`: the "bills viewed" and "changed" figures, and "Show every bill".
- `app/w/[ws]/people/page.tsx`: the legislator filter row.
- `app/w/[ws]/insights/fiscal/page.tsx`: the "Roll-up for" picker.

Left unmarked on purpose: VersionPath's version and step links, which jump to `#text` or `#diff`
by design; the compare page's Add and Remove links, which change what is compared, not how it is
shown; LawViews' treemap drill-downs and the settings tabs, which open other pages. GET filter
forms without `data-keep-scroll` (BillFilters, HearingFilters, OrderFilters, PeopleFilters,
VoteDetail, CompareForm) are forms, not links, and stay as they are.

## Consequence

A view switch clicked at any point before its own part of the page hydrates takes effect in place,
through its own handler, once that part hydrates: no document load, no jump to the top, no
skeleton. A click on a hydrated link is untouched. A new view switch built on Segmented, PagerLink,
or MenuSelect is covered already, as is any link inside `nav.seg` or `nav.pager`. A hand-made one
carries `data-hold-nav`, on the link or on the row that holds it. Holding a click can make it wait
up to 10 s on a page whose scripts fail, where before it reloaded at once. The guard relies on
React's internal `__reactProps$` key. If a React upgrade renamed it, every view-switch click would
wait 10 s and then load the page; `k673-prehydration-browser.test.ts` runs the installed React and
fails on such an upgrade.
