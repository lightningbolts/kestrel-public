# 0055 The people route

## Context

The directory of every sitting member lived at `/legislators` (decision 0039), while each member's own page was already at `/people/[id]`. Kestrel will cover more kinds of government than legislatures, such as city councils and county boards, where "legislators" does not fit. On 2026-11-22 the owner asked to rename the route to `/people`. Decision 0054 (more jurisdictions) sets the rule: pages and routes say "people", `/legislators` redirects to `/people`, and labels inside a state's pages may still say "Legislators" where only a legislature can appear.

## Decision

- **The list is `/people`.** The directory page, its filters (`leg`, `chamber`, `party`, `sort`, `q`, `page`), and "Makeup of the legislature" (`makeup`, `color`, `committee`) moved unchanged from `app/(public)/legislators/` to `app/(public)/people/(index)/`. The `(index)` group keeps its `loading.tsx` off `/people/[id]`, which can call `notFound()` (decision 0034). `/people/[id]` stays the member page.
- **`/legislators` redirects.** `app/legislators/[[...rest]]/route.ts` answers `GET` (and `HEAD`) on `/legislators` and every path under it with a 308 to the same path under `/people`, with the query string kept: `/legislators?leg=wa&page=2` goes to `/people?leg=wa&page=2`, and `/legislators/<id>` to `/people/<id>`. The Location is a relative path, so it holds behind Cloudflare and any proxy. It is a route handler, not a `next.config` redirect, so it runs through middleware like every other route: it is marked with `route.public(...)`, listed in `PUBLIC_ROUTES` as `/legislators/[[...rest]]`, and counts against the public IP rate limit (AGENTS.md rule 17). The helpers are in `apps/web/lib/redirects.ts`.
- **Labels.** The public navigation item, the breadcrumb on the directory and on a member page, and the directory's title with no legislature chosen say "People". With one legislature chosen the title still says "Washington legislators" or "Members of Congress", since only a legislature can appear there. "Your legislators" (`/reps`) and "Followed legislators" keep their names; both list only legislators today.
- **Links.** Every internal link, the sitemap, and the spec route tables now name `/people`. Search results already linked people to `/people/[id]`, so `resultHref` needed no change. The search group label stays "Legislators" until another kind of body is loaded. The directory's shared-cache key still begins with `"legislators"`; it is an internal key, not an address.

## Consequence

- Old links and bookmarks to `/legislators`, with any filters, keep working and search engines move to `/people`.
- The `/legislators` path is reserved for the redirect. A future page there would have to remove it.
- When city councils or county boards are loaded, the `/people` directory needs a filter for the kind of body; the route and navigation label already fit.
