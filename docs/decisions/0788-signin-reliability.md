# 0788. Sign-in reliability

## Context

The Gemini Neon changes of 2026-12-17/18 (PRs 934, 936, 937) made sign-in feel inconsistent:

1. Saved Ask Kestrel chats disappeared and reappeared. `loadThreadPage` / `loadThreadSearch`
   turned a 401 into an empty list, and `loadThreadPage` aborted after 5 s, so one transient 401 or
   a slow read showed an empty history with no error.
2. A signed-in reader landing on `/sign-in` saw the sign-in form with a "?" avatar in the public
   header, because the page never checked the session and `navUser` could fail or return null while
   the session was valid.
3. `auth.getClaims` failed transiently in `middleware.ts`. The likely cause is concurrent refreshes
   of the same refresh token: a Next prefetch and the real navigation (or parallel RSC requests)
   each built a fresh `@supabase/ssr` client and, when the access token was within the expiry margin,
   each called the token endpoint with the same refresh token. Supabase rotates the refresh token, so
   the second, racing request failed and could drop the reader to sign-in.

## Decision

- **History 401s surface the session, never an empty list.** `loadThreadPage` and `loadThreadSearch`
  no longer map a 401 to an empty result. Before declaring the session ended they retry the request
  once after 500 ms, so a refresh already in flight can land; if the retry still answers 401 they
  throw `SessionEndedError`. `createThreadList` turns that into a new `ThreadListState` status
  `session`, which `ChatsList` renders as "Your session ended." with a Sign in link (back to the
  current page) and a Retry. A network error or 5xx still throws, so the list keeps its Retry state.
  The 5 s `AbortSignal.timeout` is removed: a slow read is a visible loading state, not a silent miss.
- **`/sign-in` and `/sign-up` redirect a signed-in reader, once the app identity resolves.**
  Both pages call `signedInDestination` (`lib/auth.ts`), which returns null when signed out, and
  otherwise resolves `currentUserId()` before redirecting to the `safeNext`-validated `redirect_url`
  (falling back to `/w`, and to `/w` again for a return path of `/sign-in` or `/sign-up`). A valid
  Click session with no email and no existing `app.users` row resolves to null, so `/sign-in` and
  `/w` cannot bounce each other forever; the sign-in page then shows a terminal recovery message
  (`signedInWithoutAccount`), never a redirect loop.
- **A prefetch never rotates the refresh token.** In `middleware.ts`, a Next prefetch (or a browser
  speculation prefetch) never builds the `@supabase/ssr` client at all. That client refreshes a
  token inside the expiry margin even with `autoRefreshToken: false`: `createServerClient` forces
  `autoRefreshToken: false` but also registers an `onAuthStateChange` handler whose
  `INITIAL_SESSION` emission reads the session through `getSession()`, and `__loadSession`
  refreshes a token inside `EXPIRY_MARGIN_MS` (90 s) unconditionally — the `autoRefreshToken` gate
  only covers the background-tick path. So a prefetch extracts the access token from the session
  cookie (`accessTokenFromCookies`) and verifies it against Click's JWKS directly
  (`verifyAccessToken`), a copy of auth-js `getClaims(jwt)`'s verification: decode the JWT, check
  `exp`, fetch `/.well-known/jwks.json`, and check the RS256/ES256 signature with Web Crypto. That
  path never calls the token endpoint, so the racing prefetch cannot consume the refresh token
  ahead of the request that owns the navigation. Only a real navigation or API call builds the
  client and may refresh.
- **The avatar falls back to the session claims, never "?".** `navUser` retries once on a failed
  read and, if the profile is still unavailable, returns the reader's name, email, and avatar from
  the session claims (`sessionProfile` in `lib/auth.ts`). One shared `headerIdentity`
  (`lib/data/account.ts`) resolves the signed-in reader's identity from the verified claims plus the
  optional `app.users` profile — even when `currentUserId()` throws before the read runs — and the
  public layout, the assistant layout, and the workspace header all use it, so a valid session never
  shows a "?" avatar.
- **A confirmed session loss hides the cached conversations.** The Drawer derives `sessionEnded`
  from the thread list's `session` status (not the mount-time sign-in cookie), cancels the running
  turn, and renders the signed-out state with no sidebar and no cached turns, so a reader cannot see
  the previous reader's conversations after their session ends.
- **The saved-chat controllers recover correctly.** `createThreadList.retry()` reloads from both
  `error` and `session`; each load takes a generation so a slow list result that lands after
  `sessionEnded()` (or a reset) is dropped instead of overwriting the newer state. A malformed 200
  (a body that is not a `{ threads: [...] }` shape) is a loading failure, so the empty state is
  reserved for a real empty collection. The search controller distinguishes a 401 (`sessionEnded`,
  which outranks an ordinary failure) from a 5xx (`failed`), and exposes its own `retry()`.
- **Chat titles and snippets live in one module.** `chatTitle`, `threadTitle`, `plainSnippet`, and
  the new `storedTitle` (the Drawer's "a stored title that is still a raw question gets the page
  subject" rewrite) stay together in `lib/assistant/client/history.ts`; the Drawer imports
  `storedTitle` instead of rewriting inline, so there is one copy of each rule.

## Consequence

- A transient 401 no longer shows an empty history, and a slow saved-chats read simply waits. The
  session-ended state has a Sign in link and a Retry, so the reader is never stranded on "No chats".
- A signed-in reader who reaches `/sign-in` or `/sign-up` goes straight back to where they were going,
  and a racing prefetch can no longer sign anyone out by consuming a refresh token.
- The public header's avatar shows an initial from the session's name or email whenever the account
  read is unavailable, instead of "?".
- `storedTitle`, `SessionEndedError`, and the `session` list status are new, additive surface; no
  existing list state or title rule changed its meaning.

## Review fixes (round 1)

The independent review (Codex gpt-6.3-astra) found that the original middleware fix did not work
and that a confirmed session loss still left cached conversations visible. The fixes above, added
in this round, close each finding:

- The prefetch path now verifies the access token against Click's JWKS directly rather than
  building the `@supabase/ssr` client, because the client's `onAuthStateChange` handler refreshes
  within the expiry margin regardless of `autoRefreshToken` (see the prefetch bullet).
- The Drawer hides cached conversations and search results on a confirmed session loss, and the
  list/search controllers invalidate obsolete in-flight results, recover from the `session` state,
  and treat malformed 200 responses as failures.
- `signedInDestination` resolves the application identity before redirecting, breaking the
  `/sign-in` ⇄ `/w` loop, and the header identity is resolved once and shared across the public,
  assistant, and workspace headers.

## Review fixes (round 2)

The supervisor review found that round 1 moved the refresh off the prefetch but left it on the
server component: `sessionClaims()` built the `@supabase/ssr` client and called `getClaims()`, which
refreshes a token inside the 90 s expiry margin through `getSession()`. A server component cannot
write cookies (the `setAll` catch swallows the write), so that refresh rotated the refresh token at
Click and threw the new one away; the browser kept the old, now-revoked token, and the next real
navigation signed the reader out. With round 1 the prefetch no longer refreshed, so the prefetch's
server-component render became the one that lost the token.

The fixes in this round close the gap:

- **Server components never refresh.** `sessionClaims()` reads the access token from the session
  cookie (`accessTokenFromCookies`) and verifies it directly against Click's JWKS
  (`verifyAccessToken`), the same path as the middleware prefetch, and returns the full claims
  (`email`, `user_metadata`, ...). Only the middleware's non-prefetch path may refresh, and it
  already rewrites the request cookies, so server components see the fresh token.
- **`verifiedAccount()` passes the verified access token to `getUser(token)`.** `getUser()` without
  a token reads the session through `getSession()` and can refresh; with the token it is a plain
  server call to `/user` that does not rotate the refresh token.
- **`verifyAccessToken` is hardened.** It rejects a token whose `iss` is not `<url>/auth/v1` (with
  any trailing slash stripped) and a token whose JWK `alg` (when present) differs from the header
  `alg`, and it returns the verified payload rather than only `sub`.

## Supervisor fix (round 3)

`verifiedAccount()` (called on every `/w` load, the invite page and workspace settings) no longer builds the `@supabase/ssr` client: it reads `/auth/v1/user` directly with the verified access token (`fetchAuthUser` in `lib/supabase.ts`), so no server-component read can refresh and rotate the refresh token. Route handlers that can write cookies (`/auth/callback`, `/auth/sign-out`) and the middleware navigation path keep the client.

A token with no asymmetric key to check it locally (an HS256 project, or a key id missing from the published set) is checked the way auth-js `getClaims` checks it: one GET to `/auth/v1/user` with the token. That is a read and never a refresh, so it keeps the no-rotation guarantee. The issuer check applies to locally verified tokens.
