# 0473 Serve anonymous public pages from the edge and trim the heaviest payloads

- Date: 2026-12-03
- Task: K-415

## Context

The owner's rule (2026-12-03) is that every page loads within 1 second, and preferably within 0.5 seconds. Measured from California, `/sign-in` reached its first byte in 0.12 s, but every data page took 0.32 to 0.70 s, and `/dashboards` sent 867 KB of HTML. A Neon review gave four causes. Each was checked in the code:

1. **Held.** Every public page exports `dynamic = "force-dynamic"`. `/bills` sends `Cache-Control: private, no-cache, no-store, max-age=0, must-revalidate` (production, 2026-12-03), so no HTML is cached anywhere. The Worker runs in `aws:us-east-2` for every visitor (decision 0037).
2. **Held.** `middleware.ts` called `sessionUserId()` (`supabase.auth.getClaims()`) on every request before `gate` checked for a public path. `app/(public)/layout.tsx` called `hasSession()` again only to choose between "Sign in" and "Workspace". Both ran when the request had no auth cookie at all.
3. **Held in part.** On production, `/dashboards` was 887,941 bytes: 252 KB of HTML markup (of which the three tables were 232 KB) and 636 KB of inline RSC payload. That payload held the two legislature tables' server-rendered trees (372 KB of rows) and the map's props (138 KB). K-325 (decision 0398) had already trimmed the map's props to the fields it reads, so each legislature's figures went out three times: as table HTML, as the tables' RSC tree, and as the map's props. The district map page did the same with its district table (wa-lower 342 KB, ca-lower 483 KB).
4. **Held in part.** The public bill list, the people directory, roll calls, and the dashboards tables already turned prefetch off (K-325, K-340). The votes list, hearings, a committee's members and hearings, a member's bills, the executive orders list, the workspace bill tables, the drafts table, the activity feed, the board, the folder timeline, view history, and the vote grids still prefetched every row.

Earlier decisions on caching:

- Decision 0009 kept every public page out of shared caches because the bill, hearings, reps, and civic pages read the district cookie, and a shared page would show one reader's legislators to the next. It left "caching for the cookie-free pages" for later, when traffic needs it.
- Decisions 0035 and 0062 cache shared data (`sharedRead`), not pages, for the same reason.

The reason in decision 0009 still holds for a request that carries the district cookie, and does not apply to a request without one. So this decision caches only requests with no such cookie and does not override 0009 for anyone else.

## Decision

### Anonymous fast path

- `lib/edgeCache.ts` exports `hasAuthCookie`. A Supabase session cookie is `sb-<project>-auth-token`, split into `.0`, `.1`, and so on when long, and `sb-<project>-auth-token-code-verifier` during an OAuth round trip.
- Without one, `getClaims` can find no session. So the middleware sets the user to null without building a client. `lib/auth.ts` (`sessionClaims`, behind `hasSession` and `currentUserId`) returns null the same way.
- `gate` is unchanged. A non-public route still answers 401 without a session, and every route keeps its rate limit. The auth sweep test passes unchanged.

### Edge cache

- `worker.ts` is the Worker's entry (`"main"` in `wrangler.jsonc`), using OpenNext's custom Worker pattern. It runs `serveWithEdgeCache` and then OpenNext's generated `.open-next/worker.js`, which still runs the middleware and the page.
- **Cacheable request:** a `GET` for a public page path, as a full document (no `_rsc` parameter, no `RSC`, `Next-Router-State-Tree`, or `Next-Router-Prefetch` header, no `Authorization`), with no auth cookie, no district cookie (`kestrel_districts`), and no workspace cookie (`kestrel_ws`).
- **Never cacheable paths:** `/api`, `/auth`, `/oauth`, `/.well-known`, `/invite`, `/unsubscribe`, `/sign-in`, `/sign-up`, and `/health`. Workspace routes are not public, so they never qualify.
- **Stored answers:** only a 200 HTML answer to a cacheable request that sets no cookie. It is stored in the Workers Cache API (`caches.default`) and sent with `Cache-Control: public, max-age=0, s-maxage=60`.
  - Browsers keep nothing (`max-age=0`), so a reader who signs in never sees an old "Sign in" link from their own cache.
  - The 60 seconds sit on top of the shared reads' 5 minutes, so the owner's 5-minute freshness goal holds within a minute.
- **Every other page answer** (HTML or RSC) is `private, no-store`: an auth, district, or workspace cookie, a workspace route, a non-200 status, or a `Set-Cookie`. JSON and other answers keep the header their route chose.
- `stale-while-revalidate` is left out. The Cache API ignores it, and a browser would apply it to its own copy, which is the stale "Sign in" case above.
- **Rate limit on a hit.** A cache hit skips the middleware, so `serveWithEdgeCache` first counts it against the same public or prefetch limit through `gate` and the Workers rate limit bindings (`bindingLimiter`, now shared with `defaultLimiter`). A miss is counted once, by the middleware.
- The pages keep `dynamic = "force-dynamic"`. They read cookies, so Next.js cannot prerender them, and the cache sits in front of Next.js rather than in it.

### Dashboards payload

- The dashboards index's two legislature tables are now a client component (`components/LegislatureTables.tsx`, a `"use client"` wrapper around `LegislatureTable`). Each table row is the map's row from `mapStates(states)` spread into a new object with the two fields only the table reads (`kind` and `sessionName`). Its figures, chambers, sources, and makeup are therefore the very objects the map gets. The map's props are unchanged (K-325's budget test still holds).
- React's RSC encoder sends an object it has already sent as a reference to the first copy (`writtenObjects` in `react-server-dom-webpack`). So each legislature's figures are sent once, in the props, and the server renders the tables' HTML from them. Only each row's few top-level strings (abbreviation, name, time zone, session) go out twice.
- The district map page's table and its list of blank reasons moved into `components/DistrictTable.tsx`, a client component given `m.data.districts`, the same array the map gets.
- Times in these tables keep the server's text when a browser's `Intl` words them differently (`suppressHydrationWarning` on each `<time>`).
- The district maps table on the index stays a server component. It holds no figures.

### Prefetch

- The row links of every list in context point 4 render with `prefetch={false}`. `BillNo` takes an optional `prefetch={false}` for the workspace lists that use it.
- Primary navigation (the public header, `NavLink`, and crumbs) keeps the Next.js default.

## Measurements

### Production, before (2026-12-03)

Measured from the archbox with three requests per page. The fastest and median times are warm; the slowest is usually the first request.

| Page | First byte (fastest, median, slowest) | HTML |
| --- | --- | --- |
| `/` | 0.04, 0.05, 0.06 s | 83,646 B |
| `/bills` | 0.04, 0.04, 0.05 s | 181,627 B |
| `/people` | 0.04, 0.04, 0.04 s | 358,485 B |
| `/votes` | 0.04, 0.05, 0.31 s | 130,128 B |
| `/dashboards` | 0.04, 0.05, 0.05 s (0.57 s on a first request earlier) | 887,941 B |
| `/dashboards/districts/wa-lower` | 0.04, 0.05, 0.52 s | 342,033 B |
| `/dashboards/districts/ca-lower` | 0.04, 0.05, 0.52 s | 483,345 B |

### Local production build, before and after

Both builds are `opennextjs-cloudflare build` run under `wrangler dev`, one of `origin/main` at e8d87348 and one of this branch, reading the same database: the dashboard seeds of `test/dashboards-setup.ts` with the dashboard job run, which covers 5 legislatures and 3 district maps. Each page was requested 6 times. "Warm" is the median of requests 2 to 6. "Cookie" sends a district cookie, which is never cached.

| Page | HTML before | HTML after | RSC payload before → after | First request before → after | Warm before → after | Cookie, after |
| --- | --- | --- | --- | --- | --- | --- |
| `/dashboards` | 89,147 B | 58,090 B | 50,545 → 24,172 B | 67 → 54 ms | 25 → 5 ms | 20 ms |
| `/dashboards/districts/wa-lower` | 56,377 B | 45,378 B | 31,345 → 22,040 B | 39 → 19 ms | 13 → 6 ms | 15 ms |
| `/bills` | 158,455 B | 158,472 B | (unchanged) | 73 → 36 ms | 26 → 5 ms | 34 ms |
| `/people` | 80,071 B | 80,106 B | (unchanged) | 207 → 37 ms | 24 → 5 ms | 22 ms |
| `/` | 45,655 B | 45,672 B | (unchanged) | 41 → 18 ms | 16 → 6 ms | 17 ms |
| `/votes` | 24,475 B | 24,492 B | (unchanged) | 35 → 14 ms | 11 → 6 ms | 12 ms |
| `/hearings` | 24,401 B | 24,418 B | (unchanged) | 53 → 19 ms | 13 → 5 ms | 14 ms |

- On `/dashboards`, a figure's id appeared 3 times per figure at the median (7 at most) before, and 2 (3 at most) after: once as the table's link and once in the shared props.
- **Production `/dashboards` estimate.** Taking the production page of 2026-12-03 and removing the tables' RSC rows (372 KB of rows plus about 11 KB of wrappers, about 440 KB once escaped in the page) leaves about 450 KB. The 300 KB target is not met.
- What remains is the tables' own HTML: 232 KB for 52 legislatures, 139 KB of it the seats-by-party table, where every count and share links to its members (AGENTS.md section 8), plus the 138 KB of props the map needs to draw.
- Brotli sends the page at roughly a tenth of that size. Reaching 300 KB needs a design change, such as moving the seats table behind a link to its own page or into the map's state panel. This task does not make one.

## Consequence

- An anonymous visit to a public page within 60 seconds of another, in the same Cloudflare location, skips the page render, the shared-read lookups, and the D1 tag check. A signed-in reader, a reader with districts, and every workspace page are unchanged and private.
- **Where the cache lives.** The Worker runs in `aws:us-east-2` (targeted placement, decision 0037), so `caches.default` is the cache of the Cloudflare location that runs it, not the visitor's.
  - A hit still pays one trip from the visitor to Ohio, which is most of the 0.3 s floor from California.
  - Serving from the visitor's own location would need the cache in front of placement: a small Worker without placement that holds the cache and calls this one through a service binding, or a Cloudflare cache setting that caches Worker answers. Both are deploy or dashboard changes outside this task.
- `wrangler.jsonc` now names `worker.ts` as `main`. The deploy (`opennextjs-cloudflare build && opennextjs-cloudflare deploy`) bundles it with the generated `.open-next/worker.js`, and `worker.ts` re-exports that file's Durable Object classes.
- **Purges.** An event purge (decision 0036) clears the shared reads but not the edge copy, so a page can show a new action up to 60 seconds after the purge.
- A new public page that shows anything from a cookie must add that cookie to `PRIVATE_COOKIES` in `lib/edgeCache.ts`, or keep the page off the public list.
- A new table that shows the same data as a client component next to it should take the same objects, as these tables do.
