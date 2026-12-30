# 0793 Retry Auth reads and cache confirmed tokens

## Context

After K-887 (decision 0788), signed-in readers were intermittently told to sign in again, most visibly
in Ask Kestrel, which makes many requests in a row. Worker logs showed `auth.getClaims failed` with
`AuthRetryableFetchError`, status 0, on about one request in eight. Click's Auth logs showed every
call that reached it as 200: the Worker's fetch to `/auth/v1/user` failed before any response
arrived. Click signs access tokens with HS256, so every check is one network call to its Auth
server, and each request made one or two of them (middleware, then the route's own read).

## Decision

- `authFetch` in `lib/supabase.ts` retries a GET or HEAD to Click's Auth server up to two more times
  (after 50 and 150 ms) when the fetch throws before a response. A response of any status is
  returned as is. A POST, such as the refresh-token grant, is never retried. The Auth client used
  by the middleware gets it as its `global.fetch`, and the JWKS and `/auth/v1/user` reads use it.
- `verifyAccessToken` keeps tokens the Auth server confirmed in an isolate cache keyed by the
  token's SHA-256, for at most 60 seconds and never past the token's `exp`, capped at 1,000 entries.
  Refusals are not cached.
- The middleware's non-prefetch path checks a token with more than 120 seconds left through
  `verifyAccessToken`, without building the Auth client; auth-js refreshes only inside its
  90-second margin, so nothing that needed a refresh skips one. A token closer to expiry, or one
  that path cannot confirm, goes to `getClaims` as before.

## Consequence

A dropped network call no longer signs a reader out, and a burst of requests checks a token once per
isolate minute. A token revoked at Click can pass for up to a minute longer in an isolate that
already confirmed it, which is no wider than a locally verified asymmetric token, valid until `exp`.
Moving Click to an asymmetric signing key would make these checks local (no network) altogether.
