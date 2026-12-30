# 0823. A refused prefetch is a 401, and a skeleton waits 250 ms

Amends decision 0629 (a signed-out visit redirects to sign-in), decision 0528 (the 100 ms skeleton delay), and decision 0700 (the 128 px date field).

## Context

Signed-in readers were sent to a "Sign in to Kestrel" page at random when they changed workspace tabs. A prefetch that reached the gate without a session was answered with a 302 to `/sign-in`. Next's router follows a redirect and keeps the sign-in page as that link's content, then shows it on the click, under a signed-in header.

Decision 0788 says a prefetch never refreshes an expired access token. In a built app that rule did not hold for a `<Link>` prefetch: Next deletes `next-router-prefetch` and its other router headers from the request before middleware and pages read it, so only a browser's own `Sec-Purpose` prefetch was known. The rest were treated as visits. They got the redirect, counted against the visit limit, and refreshed the token. Several at once can race for one refresh token, which is the likely reason a session was missing; that race was not reproduced. Unit tests missed this because they call the middleware directly.

A tab change usually takes 120 to 240 ms, so the skeleton that showed at 100 ms flashed on most clicks.

In a workspace's bill table, eight stage pips were wider than the Stage column and ran over the sponsor. The table has a fixed layout, so a shortfall comes out of the title: a list with row boxes and Remove left the title 62 px at a 1,280 px window and 6 px at 700 px.

On a legislator's page, Follow's menu, a `<div>`, sat in a `<p>`. A browser moves it out while it reads the HTML, so React's hydration failed (error 418) for signed-in readers.

## Decision

1. **A prefetch without a session gets an empty 401** with `cache-control: private, no-store`, never a redirect. Next's router keeps no page for it, and a click then loads the page as a document, which can refresh the session. JSON and `/api/` callers keep their JSON 401. A real visit still redirects, and that redirect is `private, no-store` too.
2. **`worker.ts` marks a prefetch before Next runs**, with `x-kestrel-prefetch`, and `isPrefetch` reads the mark. A client can send the mark itself; as with the other headers, that only moves it to the prefetch limit (decision 0037) and gets it a 401 in place of a redirect. `next dev` and `next start` do not run `worker.ts`, so check prefetches with `opennextjs-cloudflare preview`.
3. **The footer's Your workspaces link is not prefetched**, so public pages still log no 401, the reason decision 0629 gave for the redirect.
4. **`SHOW_DELAY_MS` is 250.** The old page, with its link's pending mark, stays up to 250 ms.
5. **The bill table's Stage column is 136 px, with 10 px pips and 2 px gaps.** The table's least width is its fixed columns plus 134 px for the title, and each optional column (row boxes, Owner, Client, Remove) adds its own width. Past that the table's box scrolls. At 1,280 px a list an editor can change scrolls sideways to reach Remove, as decision 0492 already allows, in exchange for a title that can be read.
6. **The account bar drops what does not fit.** The workspace's name is at least 96 px wide, and is hidden at 900 px and below, where the page's breadcrumbs carry it. Public site and Workspaces are hidden at 800 px and below, where they ran under Search; the avatar menu holds both.
7. **A date field is at least 156 px wide.** Two no longer fit side by side on a 320 px phone, so Floor votes stacks its pair as Bills and Hearings do.
8. **A Track, Follow, or Pick button never goes inside a `<p>`.** A test checks the source.

## Consequence

A click on a link whose prefetch was refused is a full page load, once, instead of an in-place change. A signed-in reader whose token expired while idle can see 401 prefetches in the browser's console. Prefetches no longer refresh a session, so a real visit is the only request that does.
