# 0481 Send the not-found page's HTML when notFound() aborts the page

- Date: 2026-12-03
- Task: K-423

## Context

Decision 0068 says public pages work without scripts. On production (deploy of #503),
`/bills/zz/9999/hb-1` answered 404 with 18.8 KB whose `<body>` held only the hidden streamed
metadata (`<div hidden><!--$?--><template id="B:0">…`), an empty `<div hidden id="S:0">` and
scripts. With scripts off the page was blank. With scripts on, the browser drew "Page not found"
in the header and footer from the script payload.

### Root cause

It is not our layouts, `PageLoading` or the streamed metadata. It is how Next.js 15.5 renders a
`notFound()` thrown while the HTML shell is still being rendered:

1. Our public pages have no `loading.tsx` (decision 0068), so a page's `notFound()` happens inside
   the shell. React's server renderer (Fizz) has no error boundaries: Next's
   `HTTPAccessFallbackBoundary`, which shows `not-found.tsx`, is a client class boundary that only
   works in the browser. The thrown error aborts the whole shell.
2. Next catches the abort in `renderToStream` (`server/app-render/app-render.js`), sets the status
   to 404, and renders a fallback document from `getErrorRSCPayload`: a fixed
   `<html id="__next_error__"><head/><body/></html>` plus the metadata. The real tree goes only
   into the inlined script payload, so the browser builds the not-found page after hydration.
3. A bare Next.js 15.5.29 app with one layout, one `not-found.tsx` and one page that calls
   `notFound()` gives the same empty body (checked with `next build` and `next start`, with a
   browser and a Googlebot user agent alike). So every route that calls `notFound()`, public and
   workspace, has this problem, and nothing in our code can fix it alone.

Options weighed:

- **Render the not-found page inline and throw `notFound()` inside a `<Suspense>`.** The HTML is
  right, but a Suspense error comes after the shell is sent, so the status is 200 with
  `noindex` (a soft 404). The task requires 404.
- **Put the not-found page into the error document.** The document is built inside Next from a
  fixed tree; there is no hook for it.
- **A middleware rewrite to the not-found route.** Middleware cannot know a record is missing
  before the page reads the database.
- **A Worker wrapper that renders a second request when it sees `__next_error__`.** It would run
  only on Workers, not in `next start` or the tests, and needs an internal route per layout.
- **Patch Next's renderer to render the not-found boundary on the server.** Chosen. Next already
  does this for a server action's `notFound()` (`createNotFoundLoaderTree`, then
  `renderToStream` again with status 404).

## Decision

- **A pnpm patch, `patches/next@15.5.31.patch`,** registered in the root `package.json`
  (`pnpm.patchedDependencies`). It changes only
  `dist/compiled/next-server/app-page.runtime.prod.js`, the renderer `next start` and the
  OpenNext Worker both load. In `renderToStream`'s catch, when the error is a 404 (or a 403 or 401
  with a matching `forbidden.tsx` or `unauthorized.tsx`), it renders the request once more with a
  changed route tree: the deepest segment along the URL that has the boundary file keeps its
  layouts above, and its children become one page that is the boundary itself. That is the tree
  the browser's boundary would show, so the HTML, the script payload and the hydrated page match.
  The status stays 404, and the not-found metadata (title "Page not found, Kestrel", `noindex`)
  is the same as before.
  - A public page (`/bills/…`, `/people/…`, `/votes/…`, `/committees/…`, any other under
    `app/(public)`) gets `app/(public)/not-found.tsx` inside the public header and footer.
  - A workspace or embed page gets `app/not-found.tsx` under the root layout, as Next would draw
    it in the browser.
  - The second render is marked on the request, so if it fails too (a layout above the boundary
    calls `notFound()`), Next's original empty document is sent, as before.
- **Only the production renderer is patched.** The dev renderer's lines run to 450 KB, so a
  patch of it would break the 1 MB file limit (AGENTS.md rule 21). `next dev` keeps Next's
  behaviour: the not-found page draws after scripts run.
- **On a Next.js upgrade** the patch, keyed to `next@15.5.31` (ported from 15.5.29 by decision
  0830), no longer applies, so the upgrade
  must check whether Next now renders the boundary on the server (then drop the patch) or port
  the same change. `test/k423-not-found-html.test.ts` fails if the HTML loses the page again.
- **Test.** `test/k423-not-found-html.test.ts` runs `next build`, starts `next start` against the
  run's database, and reads the HTML with every script removed: a missing bill, person, roll call
  and committee answer 404 with the header, "Page not found" in `<main>` and the footer, and no
  `__next_error__`; `/bot` and `/bills` still answer 200 with their own page. The build adds
  about 35 seconds to `make test`.

Checked locally on a production build (`next start`, scripts not run):

| Path | Before | After |
| --- | --- | --- |
| `/bills/zz/9999/hb-1` | 404, 17,876 bytes, empty body | 404, 20,859 bytes, header, "Page not found", footer |
| `/people/<missing id>` | 404, 16,949 bytes, empty body | 404, 20,801 bytes, the same |
| `/votes/<missing id>` | 404, 17,713 bytes, empty body | 404, 21,221 bytes, the same |
| `/committees/zz-nope` | 404, 16,791 bytes, empty body | 404, 20,666 bytes, the same |
| `/bot` (exists) | 200, 22,853 bytes | 200, 22,832 bytes (only asset hashes differ) |

The OpenNext build carries the patched file, and under `wrangler dev` the same missing bill,
person and roll call answered 404 with the header, the page and the footer. In headless Chrome
with scripts on, the hydrated page still shows the header, "Page not found" and the footer.

## Consequence

A reader without scripts, a crawler, or a slow phone before hydration sees the not-found page on
any missing record. A 404 renders its layouts twice on the server (the first render stops at the
`notFound()`), which costs one more `hasSession()` read. The repo now carries a patch of Next.js
that a Next.js upgrade has to revisit.
