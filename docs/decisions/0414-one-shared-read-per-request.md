# 0414 Each shared cache entry is read once per request on list pages

## Context

The Neon speed review of the website (2026-12-01, finding 3a) found that `sharedRead`
(`apps/web/lib/cache.ts`, decision 0037) has no per-request memo. A page whose `generateMetadata`
and body call the same loader reads and decodes the same cache entry twice per request: the people
directory (`readDirectory`: the legislature list and the directory page, four reads), the district
map page (`["district-map", map]`), the executive orders page (`loadOrders`), and the bill list
(`["bill-legislatures"]`). The member, committee, vote, and bill pages already share their reads
through React `cache()` in `lib/data/pageLoads.ts`.

## Decision

1. Each of the four pages wraps its loader in React `cache()` at module level, as
   `lib/data/pageLoads.ts` does: `readLegislatures` and `readDirectoryOnce` on the people page,
   `readMap` on the district map page, `loadOrdersOnce` on the executive orders page, and
   `readLegislatures` on the bill list.
2. `cache()` compares arguments by identity, and the title and the body each parse their own copy
   of the search parameters. So an object argument is passed as its JSON text: the people page
   passes `JSON.stringify` of the parsed `DirectoryQuery`, and the executive orders page passes
   `JSON.stringify` of the search parameters, parsing it back inside the cached function. Equal
   queries give equal strings, so the title and the body share one read.
3. `sharedRead`, its cache keys, and its tags are unchanged. The memo lasts one request (React
   scopes `cache()` to a server render), so it never serves one reader's request to another and
   never outlives the shared entry's own revalidation.

## Consequence

A list page reads each shared entry once per request instead of twice. A new page whose title and
body share a read wraps the loader the same way. `apps/web/test/k342-one-read-per-request.test.tsx`
counts the reads with a request scope that compares arguments by identity, as React does.
