# 0830 Next.js 15.5.31 and OpenNext 1.21.2

- Date: 2026-12-21
- Task: K-928

## Context

Next.js 15.5.31 (published 2026-12-15) is the December security release. It fixes, among others, a
platform credential leak through Server Action redirect chains, an unsafe `distDir`, a denial of
service in automatic HEAD handling of streaming route handlers, two image optimizer denial of
service bugs, a cross-origin prefetch XSS, and an authorization bypass in middleware through
duplicate query parameters. `@opennextjs/cloudflare` 1.21.1 and later require it
(`next: >=15.5.31 <16 || >=16.5.2`). Kestrel ran Next.js 15.5.29 with `patches/next@15.5.29.patch`
and `@opennextjs/cloudflare` 1.20.17. There is no 15.5.30.

## Decision

- **Next.js 15.5.31** and `eslint-config-next` 15.5.31. Stay on Next.js 15.
- **`@opennextjs/cloudflare` 1.21.2**, the newest 1.21 release (2026-12-18). It brings
  `@opennextjs/aws` 4.3.1, `glob` 14 in place of `glob` 13 and `path-scurry` 2, `minimatch` 11, and a
  direct `esbuild`, and it drops `cloudflare` 4.5.0. No unrelated direct dependency changed. `wrangler` 4.165.0 already meets the new `^4.160.1` peer.
- **The patch is ported, not dropped.** Upstream 15.5.31 still renders the not-found boundary only in
  the browser. `patches/next@15.5.31.patch` is the same single insertion as before, in
  `dist/compiled/next-server/app-page.runtime.prod.js`, in the catch of `renderToStream`, right
  after the status is set and before the error document is built (decision 0481). The old patch did
  not apply because other text on the same minified line changed (two local names swapped between
  `N` and `$`); the code the patch uses (`ip`, the tree argument, `t`, `i`) is unchanged. The
  insertion: for a 404, 403 or 401 whose deepest segment has `not-found`, `forbidden` or
  `unauthorized`, render once more with a tree whose children are that boundary, and mark the
  request so a second failure falls back to Next's own document.
- **Checks.** `test/k928-next-patch.test.ts` fails if the pinned version, the patch key, the patch
  file or the installed renderer disagree, or if the pin falls below 15.5.31. `k423-not-found-html`
  still runs `next build` and `next start`.

What the releases change for us:

| Area | Change | Effect here |
| --- | --- | --- |
| Middleware | Duplicate query parameters no longer bypass it (Next.js). OpenNext 1.21.1 decodes percent-encoded unreserved characters in the path before routing, so the middleware sees `/w/x`, not `/w/%78`. | `gate` checks the decoded path, which is stricter. No code change. |
| Cache-Control | OpenNext 1.21.1 keeps a page's or route's private `Cache-Control` over middleware and `next.config` headers. | Private pages keep `private, no-store`. Checked below. |
| Cookies | No change in either range. | None. |
| Caching | OpenNext 1.21.0 caches a Pages Router `notFound`, applies every matching `afterFiles` rewrite, and revalidates stale PPR pages. 1.21.2 shrinks the Worker per route handler. | We use no Pages Router, rewrites or PPR. The Worker is smaller. |
| AsyncLocalStorage | No change. The repo does not use it directly. The patch relies on `workUnitAsyncStorage`, which the file still uses the same way. | None. |
| Skew protection | Same files as 1.20.17. | Still off (decision 0657). |

## Consequence

The app runs on the patched release. Gzip size of the Worker, from `wrangler deploy --dry-run`:

| | Total | Gzip |
| --- | --- | --- |
| Before (15.5.29, 1.20.17) | 22,799 KiB | 4,422 KiB |
| After (15.5.31, 1.21.2) | 20,531 KiB | 4,237 KiB |

Both are under the 10 MiB gzip limit of a paid Workers plan. Run locally with `wrangler dev` on the
built Worker, `/`, `/bills` and `/sign-in` answered 200, a signed-out `/w/x` answered 302 to
`/sign-in?redirect_url=%2Fw%2Fx`, `/sign-in` and the redirect sent `Cache-Control: private,
no-store`, and a missing bill answered 404 with the not-found page in its HTML.

The next upgrade must port the patch again, or drop it once Next.js renders the boundary on the
server (decision 0481).
