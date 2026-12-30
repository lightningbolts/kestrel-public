# 0629 Unknown paths render the 404; real private pages redirect to sign-in

## Context

Every path that was not a known public route answered HTTP 401 with a bare "Sign in to continue"
page from `gate` in `apps/web/lib/route.ts`. A mistyped public address therefore told a member of
the public to sign in, and the page had no header, footer, or site font. The footer's prefetch of
"Your workspaces" (`/w`) also logged a 401 on every anonymous public page.

The gate had no way to tell a real non-public route from an address no route matches. The auth
sweep already enumerates the app directory at test time, but middleware cannot read the
filesystem, so the route list must be in code.

## Decision

- `lib/route.ts` exports `PRIVATE_ROUTES`, the real app-directory paths that need a session. The
  workspace catch-all (`/w/[ws]/[...missing]`) covers every address under `/w/<ws>`. The auth
  sweep compares this list with the app's `page.tsx` and `route.ts` files, so a new private route
  cannot be omitted.
- A path that is neither public, bearer, nor private is not gated: it reaches Next so the styled
  404 renders with HTTP 404.
- A signed-out page navigation (GET or HEAD, not JSON, not `/api/`) to a real private route
  redirects with 302 to `/sign-in?redirect_url=<path+query>`, which the sign-in page already
  reads. A JSON or `/api/` caller keeps the 401 JSON answer. The middleware supplies the request
  origin because Next's response wrapper needs an absolute `Location`.
- Sign-in and sign-up render inside the public layout, so they keep the site header, footer, and
  keyboard shortcuts. Their intro is one sentence; the longer Click explanation sits behind a
  native `<details>` disclosure, which works with scripts off.
- The workspace picker has one create control: a `<details>` summary labelled "New workspace"
  opens the form, and it starts open when the reader has no workspace. Workspaces are a ruled
  list (name, role and plan, bills tracked, address), not bordered cards.

## Consequence

A typo no longer looks like a different site asking for sign-in, and anonymous public pages no
longer log a 401 from the footer prefetch. Every real non-public route still refuses JSON and API
callers without a session, so AGENTS.md rule 17 and the auth sweep hold. A new private route must
be added to `PRIVATE_ROUTES` or the auth sweep fails.
