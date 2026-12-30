# 0867 Share modules across routes, and store the route manifests once

- Date: 2026-12-22
- Task: K-970

## Context

Decision 0850 set a budget of 3,424 KiB gzip for the Worker script, about 10% above that day's 3,112.56 KiB. By the evening the deploys measured 3,412, 3,415 and 3,421 KiB, and the next, at 3,452.89 KiB, failed. Main with PR 1017 measured 3,442.61 KiB (14,156,438 bytes raw) in a local build. Nothing could ship.

The script held the same code many times over:

| Repeat | Raw bytes | Why |
| --- | ---: | --- |
| The app's own modules, copied into every route that uses them | about 2,090,000 | Webpack shares a group of modules between routes only above 20,000 bytes (`splitChunks.minSize`); most of ours are smaller |
| The client reference manifests | about 2,140,000 | OpenNext writes one object literal per page, and each lists the client modules of the whole app: 20,511 entries, 743 distinct |
| `@supabase/ssr` and `supabase-js` | about 238,000 | The sign-in form is a client component, so the server build carried a second copy for rendering it; only its buttons call the library |

Gzip looks back 32 KB, so it does not remove repeats that are megabytes apart.

## Decision

1. **`next.config.ts` lowers `splitChunks.minSize` to 2,000 bytes** in the Node server build, with no limit on how many chunks a route loads. A threshold of 200 saved only 43 KiB more and made 55 more chunks. The browser build and the middleware build keep Next's settings.
2. **`scripts/dedupe-manifests.mjs` stores each distinct manifest value once** in one table, and builds a page's manifest the first time Next asks for it. It runs after the OpenNext build in `deploy`, `preview` and `build:worker`. It rebuilds every manifest and compares it with the original, and fails the build on a difference or on a shape it does not know.
3. **The browser's Supabase client is imported through `lib/supabaseBrowser.ts`**, which the server build replaces with nothing, as decision 0850 does for the map and PDF libraries.
4. **The budget falls to 2,976 KiB**, again about 10% above the new size.

## Measured

Both built from main `771690dd` on the same machine, 2026-12-22:

| | Before | After |
| --- | ---: | ---: |
| Worker script, gzip | 3,442.61 KiB | 2,705.30 KiB |
| Worker script, raw | 14,156,438 bytes | 10,385,327 bytes |
| Start-up CPU, two rounds of 4 | 803, 858 ms | 742, 838 ms |
| First `/bills` CPU | 288, 383 ms | 366, 372 ms |
| First `/sign-in` CPU | 45, 66 ms | 39, 36 ms |
| Memory of the local runtime | 1,464, 1,468 MB | 1,235, 1,244 MB |

A second build of the old code measured 3,469.04 KiB, so the size varies by about 1% between builds. The times are within the machine's noise.

Both builds then ran side by side on copies of one database. 580 requests signed out, as an owner, as a client guest and on the Free plan gave the same status, redirect and words, but for one "Pick up where you left off" link that depends on when the last visit was saved. 84 forms gave the same answers and left the same row counts in all 41 `app` tables. Sign-in by email and the Google button worked in Chrome with no page errors.

## Consequence

- A module used by two routes and larger than 2,000 bytes is uploaded once. New pages cost about their own code.
- `lib/supabaseBrowser.ts` must be used only inside event handlers of client components. On the server its exports are undefined.
- After a Next or OpenNext upgrade that changes the inlined manifests, the build fails in `dedupe-manifests.mjs` with the reason. Removing the step from the three build scripts is a safe way back: it costs about 31 KiB gzip.
