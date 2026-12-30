# 0811. Keep the workspace page through transient Auth failures

## Context

An Insights map switch reached the workspace layout, where a second session check failed.
Sign-in recognized the reader moments later but returned them to the workspace home.
Click Auth can drop reads or return temporary errors under load. Parallel navigations can
also race to refresh the same session (decisions 0788 and 0793).

## Decision

- Retry GET and HEAD on network errors, 429 and 5xx after 50 and 150 ms. Return other
  responses immediately. All attempts share one ten-second budget. Caller cancellation
  or budget expiry stops retries. Never replay a refresh POST in `authFetch`.
- On a failed JWKS read use the last successful set for that URL without extending its
  ten-minute freshness window. Concurrent reads for one URL share a single fetch
  and its retries. After failure wait 30 seconds only if stale keys exist. Otherwise
  the next request tries again. A successful read replaces the set, even when empty.
- If a real navigation or API request gets no claims or a refresh error inside the
  120-second window, verify the unexpired access token with the shared verifier.
  Hold cookie writes until that check finishes. On success discard a racing cookie
  deletion but forward a completed rotation. Prefetches and server components never refresh.
- After successful getClaims or fallback verification, middleware remembers the claims
  for the Click access token in the updated request cookies, including a rotated token.
  `rememberVerified` only helps the render when it shares both the isolate and the
  module instance with middleware. Next/OpenNext may run them separately.
  All signing algorithms consult this module's SHA-256 token cache before network
  reads. Entries last at most one minute and never beyond token expiry. A failed
  refresh with an expired token still applies sign-out cookies.
- A failed server session check logs one category per cached render check. The verifier
  reports expired, malformed, bad-signature, no-key (missing asymmetric key and failed
  fallback), or auth-user-failed. No cookie, token or raw error message is logged.
- Middleware removes any supplied `x-kestrel-path` and sets it for workspace requests
  from the path and query. Every `requireUserId` redirect, including those from
  layouts, pages and server actions, uses `safeNext` to prefer that destination and
  falls back to the caller's validated return path.

## Consequence

A reader can keep the selected map and filters through a refresh race or sign-in.
Click signs production tokens with ES256 and publishes the public key in JWKS.
The render verifies locally against its own cached JWKS and keeps stale keys if a
refresh fails. On a cold render isolate, if both the first JWKS read and the
`/auth/v1/user` fallback fail, the reader can still be redirected to sign-in.

During a JWKS outage an old signing key can remain usable until a successful read
replaces it. Token expiry and signature checks still apply. HS256 sessions still need
a cached confirmation or a successful Auth user read. If neither is available,
the request cannot establish identity and the normal sign-in gate still applies.
