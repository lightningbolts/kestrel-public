# 0835 Other sites may not frame Kestrel, except the link cards

- Date: 2026-12-22
- Task: K-934

## Context

No page of the live site said who may show it in a frame (measured 2026-12-22 on `/`, `/sign-in`, and workspace pages). A site that frames a page can lay its own content over it and lead a signed-in reader to click something they did not mean to (clickjacking). Only report files had the headers that stop this (decision 0519).

The sign-in cookies already limit the risk. `@supabase/ssr` sets them `SameSite=Lax`, here and on joinclick.co, so a browser does not send them for a frame on another domain, and the framed page is signed out. Two gaps remain:

- `SameSite` counts every `joinclick.co` subdomain as the same site. A page on any of them could frame a signed-in Kestrel page.
- The protection rests on a cookie default that a library update or a later change could remove.

## Decision

- `worker.ts` adds `X-Frame-Options: SAMEORIGIN` and `Content-Security-Policy: frame-ancestors 'self'` to every answer, as its last step (`apps/web/lib/frameGuard.ts`). `X-Frame-Options` is for older browsers.
- Paths under `/embed/` get neither header, because other sites are meant to frame the link cards (decision 0249).
- An answer that already has both, such as a report file, is passed on unchanged. A route's other policy is kept, and ours is added to it.
- The headers are not set in `next.config.ts` or in the middleware. An edge cache hit runs neither (decision 0473), and OpenNext may answer without running a route. Every one of those answers passes through `worker.ts`.

The policy covers framing only. A policy for scripts and styles is a separate piece of work.

## Consequence

- joinclick.co and its other subdomains cannot frame Kestrel either. None does today, as far as this repo shows.
- A new page that other sites should frame goes under `/embed/`. A page there must never show a signed-in reader's data or a button that changes anything.
- `next dev` does not run `worker.ts`, so it does not send the headers.
- The files in `/_next/static` are served before the Worker runs and do not carry the headers. They are scripts, styles, and fonts, not pages.
- Tests can now import `worker.ts`: `vitest.config.ts` points the build's output at `apps/web/test/open-next-stub.ts`.
