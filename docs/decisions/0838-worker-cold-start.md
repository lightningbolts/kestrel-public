# 0838 The first request of a new Worker copy

- Date: 2026-12-22
- Task: K-937

## Context

Production, 2026-12-22: 135 loads of three warm public bill pages, past the edge cache. Median 0.44 s, P90 1.35 s, max 2.60 s. Joined by `cf-ray` to a Worker tail, 92 fast loads averaged 68 ms CPU and 178 ms wall, and 15 slow loads 525 ms CPU and 752 ms wall (up to 798 ms CPU). No errors or logs, all three bills alike. Decision 0836 said a new isolate was a guess. This tests it.

## What was measured

`opennextjs-cloudflare build`, then `wrangler dev --local` (workerd), one fresh process per trial, `scripts/k937-cold-start.mjs`. It starts the Worker, waits 3 s, then sends `/bills` four times and reads the CPU workerd's threads used (`/proc/<pid>/task/*/schedstat`) and the wall time of each. The requests carry a district cookie so the edge cache stays out of the way. The database is the local one, migrated and empty, so a page says it has no data; the cache layers are workerd's local R2 and D1. The box ran other sessions at the same time.

**The slow first request reproduces.** Main, `/bills`, 7 fresh processes: the first request took 431 ms wall and 405 ms CPU (median); the second and later ones 27 ms and 17 ms. A bill page that does not exist (`/bills/wa/2025-2026/sb-5436`, a 404) took 56 ms and 45 ms as the second path of a new process: the Next server was already loaded, the route's code was not. So most of the cost is per new copy and per route, not per request.

**Profile of the first request on main** (V8 sampler over the inspector, 351 ms busy; the profiler itself adds some). Inclusive CPU, in the order a request meets them:

| What | ms |
| --- | --- |
| OpenNext worker's `import("./server-functions/default/handler.mjs")`: evaluating the Next server bundle (React, Next, every route's module table) | 30 |
| Creating the Next server: `next-server.js` and its manifests (`loadManifests`, instrumentation) | 24 |
| The route's code: `require` of `(public)/bills/(index)/page.js` and the webpack chunks it pulls in (webpack's `require`) | 33 to 51 |
| `loadComponents` for the page | 28 to 35 |
| Middleware bundle, first use (`edgeFunctionHandler`, `middleware.js`) | 32 |
| First render (`renderToReadableStream`, JIT of the render path) | 11 to 30 |
| Cache tag lookup, first use (`hasBeenRevalidated`, local D1) | 33 to 44 |
| Parsing and compiling functions on first call (`(program)` and native, not a JS frame) | about 100 |
| Garbage collection | 7 |

The first five lines are loading code, about 60% of the request. They are `evaluate`, not `parse` of the 21 MB script: workerd compiles the script when it starts, and lazy function bodies when they first run (the `(program)` line). The 14 MB `handler.mjs` is one esbuild module, so the profile cannot say which package inside costs most; the page, its chunks and the Next server are the large single items, not one heavy library.

**Ruled out here.** Garbage collection: 7 ms of 351. A large JSON encode or decode: no such function in the profile. A stale-entry refresh in the foreground: the local run reads empty cache entries and does not exercise one, so it is not ruled out for production; but it would hit warm isolates too, and the slow loads are first loads of a copy by their CPU shape. The database connection (pg, SCRAM, about 40 ms) and the first render stay in the first request after this change, since they are real work and not loading.

## Decision

1. **Load the Next server at startup.** `worker.ts` imports `./.open-next/server-functions/default/handler.mjs` statically. OpenNext's own worker imports it inside the first request.
2. **Load the three busiest public pages at startup.** `open-next.config.ts` sets `routePreloadingBehavior: "onStart"`, which makes OpenNext call Next's `unstable_preloadEntries`. That loads every route, about 400 ms more of startup CPU locally (1116 ms against 716 ms, before limiting it), and Workers refuse a script that takes over 1 s to start. `scripts/preload-hot-routes.mjs`, which `deploy`, `preview` and `build:worker` run right after the OpenNext build, rewrites that loop to the pages in `HOT_PAGES`: the home page, `/bills` and the bill page. It throws when the loop is not found, so an upgrade of Next or OpenNext that changes it fails the build and does not silently drop the warm-up. Running it twice is safe. A page not in the list loads on its first visit, as before; the shared chunks (React, the app's libraries) are already loaded by the three.
3. **Not done: minifying.** `"minify": true` in `wrangler.jsonc` shrank the bundle from 21 to 14.6 MB and changed the first request by about 10 ms (243 against 258 ms, 3 trials, within noise), and it makes the profile and stack traces unreadable. Left out. Not done: taking pdfjs-dist, maplibre-gl, quickjs, marked and the MCP and OAuth code out of the public pages' chunks. The profile shows no single package in the first request, and the route's chunks load only what the page imports; a package a public page never imports costs a Worker nothing at run time. Do it only if a profile of the production Worker names one.
4. **`Server-Timing` on page documents.** `lib/isolate.ts` counts the requests a Worker copy has handled. `worker.ts` adds `Server-Timing: isolate;desc="first";dur=<age ms>` (`warm` after the first) to every HTML answer, after the edge cache has stored or answered with its copy, so the stored copy has none and a cached page gets this request's value. Page answers are `private, no-store` for browsers (decision 0834), so none keeps an old one. It holds a word and a number, and no visitor, route or data. The age counts from the copy's start; where the clock reads 0 at startup (workerd does), from its first request.
5. **No I/O at module scope.** The static import and the preload run while the script starts, where Workers refuse network, timers and random values. `test/k937-startup.test.ts` checks that `lib/isolate.ts` calls none when it loads, that the top level of `worker.ts` and `lib/isolate.ts` has none, and that the build step is wired. workerd, which refuses the same things at startup, ran the built Worker without complaint (the harness fails a trial on a "Disallowed operation" log line).

## Measured

Median of 7 fresh processes each, `/bills` first request, same box, run one after the other:

| | Main | This change |
| --- | --- | --- |
| First request, CPU | 405 ms | 121 ms (-70%) |
| First request, wall | 431 ms | 154 ms (-64%) |
| Second request on a path not preloaded (404 bill), CPU / wall | 45 / 56 ms | 34 / 47 ms |
| Later requests, CPU / wall | 17 / 27 ms | 25 / 21 to 30 ms |
| Startup CPU of the workerd processes, until ready | 458 ms | 771 ms |

First-request CPU fell by more than half. An earlier pair of runs, taken while other sessions loaded the box, gave 398 against 125 ms CPU and 489 against 238 ms wall. The raw trials are in the task's pull request text.

Startup CPU rose by about 300 ms. It counts the whole workerd, which also parses the script, so it is not the number Cloudflare limits, and it is under the 1 s limit locally. It could not be checked against Cloudflare's own measure here.

## Consequence

- A new copy's startup does more work, so a request that arrives with the copy waits for it; Cloudflare starts a copy during the visitor's TLS handshake, which hides most of it, but how much is not measured. The gain is that the request itself no longer carries it, and that a copy that has been up for a while is no slower than before.
- After the deploy, read the startup time `wrangler deploy` prints (it was 25 ms before). If it is near 1 s, shorten `HOT_PAGES` in `scripts/preload-hot-routes.mjs`; if a deploy fails on startup, the same list is the fix.
- Compare slow loads by the new entry: `isolate;desc="first"` against `warm`. If slow loads still come in `warm` copies, the remaining cause is elsewhere (a stale refresh, a database reconnect), and this decision did not find it.
- A plain `opennextjs-cloudflare build` preloads nothing. Cloudflare's own build of each branch runs that command, and with `onStart` always set it loaded every route and its upload failed (PR 994's first build). The package scripts set `KESTREL_PRELOAD=hot` to turn the preload on, just before the script that limits it.
- Later requests cost about 8 ms more CPU than main in this run, at the noise of a shared box; the deploy is the real check.
