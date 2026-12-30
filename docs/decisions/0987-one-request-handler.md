# 0987: Keep Next's request handler once, not in every page

- **Date:** 2026-12-28
- **Task:** K-1219. Adds to decisions 0850 and 0867 (the Worker's size) and to the patch of 0481, 0830 and 0984.

## Context

The deploy of 709e16cb on 2026-12-28 failed: the Worker script measured 2,978.61 KiB gzip against the budget of 2,976. That change added 730 bytes to a script of 11 million, and the deploy before it had measured 2,958.15.

Two things met:

- **The size moves by chance.** Gzip looks back only 32 KB, so the order of the code changes the result. One commit, built twice on the archbox, had the same raw size (11,152,368 bytes) and measured 2,965.01 and 2,974.52 KiB.
- **The script had grown** from 2,705 KiB on 2026-12-22 to about 2,958.

Most of the growth can be paid back at once. Next 15.5 writes its whole request handler into every page and route from a template (`dist/esm/build/templates/app-page.js` and `app-route.js`), so the Worker carried 81 copies of the page handler and 55 of the route handler. Webpack shares modules, and this text is inside each entry, so it cannot share it.

Options weighed:

- **Raise the budget.** The budget guards the cold start. It would hide the repeat, and the next change would meet it again.
- **Run the deploy again and hope for a luckier order.** It fixes nothing.
- **Rewrite the built files after the build.** The minifier names things differently in each page, so finding the copies is guesswork.
- **Keep one copy at the source, in the patch we already carry.** Chosen.

## Decision

`patches/next@15.5.31.patch` also moves the two handlers, word for word, to `dist/server/route-modules/app-page-handler.js` and `app-route-handler.js`. The templates import them and pass in what differs from page to page: the route module, the page's tree, and its path. The budget stays at 2,976 KiB.

## Measured

Both built from f15290f8 on the archbox, 2026-12-28:

| | Before | After |
| --- | ---: | ---: |
| Worker script, gzip | 2,965.01 KiB | 2,721.73 KiB |
| Worker script, raw | 11,152,368 bytes | 9,857,332 bytes |

Both builds then answered the same 170 signed-out requests (pages, API routes, router payloads, prefetches, a crawler and missing pages) in Cloudflare's local runtime, on one database. Two met the rate limiter in one run only. The other 168 had the same status and headers. Their content was the same in 138, differed only in a random id made for each request in 27, and in how a streamed page was cut into pieces in 3, which depends on when each query ends. Signed-in pages and forms are covered by the user journeys in CI.

## Consequence

- A new page or route costs its own code and not Next's handler as well, which was about 13 KB raw for a page and 5 KB for a route.
- `test/k1219-one-request-handler.test.ts` compares the kept handlers with the CommonJS templates Next still ships, which the patch leaves alone. A Next.js upgrade that changes a handler fails there until the patch is made again.
- Webpack's cache trusts `node_modules` by version. After changing this patch without a version bump, delete `apps/web/.next` or a local build keeps the old templates. A CI build and a deploy start without that folder.
- Dropping this part of the patch is safe: it costs about 240 KiB gzip.
