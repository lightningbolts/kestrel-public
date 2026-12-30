# 0850 Make the Worker's script smaller so a new copy starts sooner

- Date: 2026-12-22
- Task: K-950

## Context

Production on 2026-12-22 after decision 0838 went live: 195 loads of `/privacy`, joined by `cf-ray` to Cloudflare's own record. The 21 first requests of a new copy took a median 267 ms CPU and 296 ms wall inside the Worker, but 1,097 ms as the client saw it after TLS. The 174 warm requests took 34 ms CPU, 57 ms wall and 205 ms at the client. About 650 ms of a cold load happened before the request reached our code: Cloudflare fetched and compiled the 20,871 KiB script (4,294 KiB gzip) and started it (91 ms of startup). About one request in ten met a new copy. Decision 0838 left minifying out because a local test read the script from disk and could not see this cost.

## What the script held

`opennextjs-cloudflare build`, then `wrangler deploy --dry-run --outdir`: 21,257,845 bytes raw (20,759.61 KiB) and 4,378,025 bytes gzip (4,275.42 KiB). `handler.mjs.meta.json` and the bundle's module comments put the bytes this way:

| Part | Raw bytes | Note |
| --- | ---: | --- |
| Next server bundle (`handler.mjs` in the Worker) | 19,963,289 | Includes all routes' server chunks, React, Next, inlined manifests |
| Inlined manifests (`load-manifest.external.js`) | 1,982,985 | Next client-reference manifests, inlined by OpenNext because Workers has no readable `fs` |
| Webpack chunk `6288.js` (MapLibre GL) | 1,098,216 | Dynamic `import("maplibre-gl")` from client map components still built for server rendering; 297,208 bytes gzip |
| Webpack chunk `7284.js` (PDF.js) | 449,184 | Dynamic `import("pdfjs-dist")` from `PdfCanvasViewer` still built for server rendering; 134,321 bytes gzip |
| Middleware bundle | 725,316 | Needed for every request |
| Webpack chunk `2169.js` | 612,013 | Shared server code (drizzle, schema, app helpers) |
| OpenNext cloudflare pieces | ~75,000 | Images, init, skew protection, durable objects |
| `pg` and its dependencies in `handler.mjs` | ~73,000 | Server queries |

QuickJS was not in the server bundle; its name appeared only in Next's React loadable manifest string. The PDF worker and MapLibre worker files were copied beside the build but not bundled into the Worker script. The MCP and OAuth code is used by live endpoints and stayed. The inlined client-reference manifests are needed at run time and stayed.

## Decision

1. **Minify the uploaded script, drop function names, keep source maps.** `wrangler.jsonc` sets `"minify": true`, `"keep_names": false` and `"upload_source_maps": true`. Wrangler's default `keep_names: true` wrapped every function in `__name(...)`; leaving names out cuts the raw script further, and the uploaded source map keeps stack traces readable. Minify alone had measured 3,719.59 KiB gzip (14,307.31 KiB raw, -13.0% gzip); it did not reach the target on its own.
2. **Keep browser-only libraries out of the server build.** `next.config.ts` adds exact server-only webpack aliases to `false` for `maplibre-gl$`, `pmtiles$` and `pdfjs-dist$`. These components load those libraries only in an effect or an event handler on the client; server rendering never calls them. The client chunks and worker files stay in the assets, so the map and PDF viewer still work in the browser. The server bundles no longer carry the MapLibre and PDF.js copies.
3. **A gzip budget in the build.** `scripts/check-worker-size.mjs` runs after `preload-hot-routes.mjs` in `deploy`, `preview` and `build:worker`. It bundles the Worker with `wrangler deploy --dry-run --outdir` and fails when the gzip size passes 3,424 KiB, about 10% above the new 3,112.56 KiB, printing raw and gzip sizes. `test/k950-worker-size.test.ts` covers under, over, missing file, the script wiring, the wrangler settings and the server-only aliases.
4. **Not done: splitting the Worker in two.** The remaining large items are the Next server runtime and the inlined route manifests, which every page needs; the 25% gzip target was reached without a split. Not done: removing the MCP/OAuth routes or the Durable Object's exported classes.

## Measured

| | Before | After | Change |
| --- | ---: | ---: | ---: |
| Upload raw | 21,257,845 bytes (20,759.61 KiB) | 12,546,311 bytes (12,252.26 KiB) | -41.0% |
| Upload gzip | 4,378,025 bytes (4,275.42 KiB) | 3,187,265 bytes (3,112.56 KiB) | -27.2% |

`scripts/k937-cold-start.mjs --paths /bills`, 5 fresh `wrangler dev --local` processes each (3 then 2 in two runs), on the archbox while other sessions ran:

| | Before | After |
| --- | ---: | ---: |
| First request CPU, median | 437 ms | 384 ms |
| First request wall, median | 535 ms | 569 ms |
| First request CPU, all trials | 400, 457, 437, 493, 418 | 389, 747, 336, 384, 373 |
| First request wall, all trials | 503, 572, 535, 622, 471 | 569, 1240, 650, 472, 406 |
| Later requests CPU / wall, median | 39 / 65 ms | 36 / 51 ms |
| Startup CPU median | 1,125 ms | 861 ms |
| RSS median | 1,574 MB | 1,355 MB |

One after trial met heavy load on the shared box (747 ms CPU, 1,240 ms wall); the wall median moved within noise while CPU fell 12%. A local run reads the script from disk, so it still cannot measure Cloudflare's fetch and compile cost; the 27.2% gzip reduction is the part that is expected to shorten the ~650 ms before a cold request reaches our code, and the deploy is the real check.

`wrangler dev` on the same built Worker answered these with the same status before and after: `/` 200, `/bills` 200, `/bills/wa/2025-2026/sb-5436` 404, `/connections` 200, `/dashboards` 200, `/privacy` 200, `GET /mcp` 401, `POST /mcp` 401, `/.well-known/oauth-authorization-server` 500 in local dev both times (missing OAuth KV binding locally), and an unknown page 404. Page body byte counts were identical.

## Consequence

- The uploaded script is 1.19 MB smaller gzip. The next production deploy should be compared with the 4,294 KiB script size and the 650 ms pre-request cost recorded here; startup time from `wrangler deploy` and the `isolate` timing entry remain the live checks.
- The size check costs a wrangler dry-run bundle (about 3 s locally) during deploy and preview. **Decision 0867 lowered the budget to 2,976 KiB.** Raising the budget means re-measuring the script and updating `MAX_GZIP_KIB` in `scripts/check-worker-size.mjs` and the number in this decision.
- The server-only aliases mean a future server component must not import `maplibre-gl`, `pmtiles` or `pdfjs-dist` at render time; those libraries are for client components' effects and handlers only.
