# 0834 Browsers keep no page, and each deploy has its own edge cache

- Date: 2026-12-21
- Task: K-933

## Context

Decision 0473 stores signed-out public pages in the Workers Cache API with `public, max-age=0, s-maxage=60`, so that browsers keep nothing. In production the first answer said that, but every answer from the cache said `public, max-age=14400, s-maxage=60` (measured 2026-12-21). Cloudflare raises a stored answer's `max-age` to the zone's Browser Cache TTL, which is four hours on the Click Platforms zone. Two things followed:

1. A browser kept a signed-out page for up to four hours. Someone who then signed in could be shown that copy, with its "Sign in" link.
2. A page names its own build's styles and scripts, and a deploy deletes the last build's files. After a deploy, a kept copy of `/bills` asked for four stylesheets that answered 404, and drew without them. The edge's own copy did the same for up to a minute.

## Decision

- Every page answer leaves the Worker as `private, no-store`, on a miss and on a hit. Only the stored copy carries `public, max-age=0, s-maxage=60`.
- The key of a stored page is its address and the deployed version's id (the `version_metadata` binding). A new deploy starts with no stored pages.
- The zone's Browser Cache TTL is not changed. The zone also serves other Click Platforms sites.

This replaces the browser part of decision 0473. Which requests may be cached, and for how long, is unchanged.

## Consequence

- A reader's browser always asks the edge for a page. The edge still answers signed-out readers from its cache.
- Copies that browsers kept before this deploy last until their four hours end. The server cannot reach them.
- The first signed-out reader of each page after a deploy waits for the page to be built once.
- A tab left open across a deploy can still ask for a script that is gone. This decision does not change that.
