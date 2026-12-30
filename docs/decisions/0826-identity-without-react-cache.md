# 0826 Identity without React cache

## Context

On the live site a signed-in reader was sometimes treated as signed out: 20 of 36 sequential signed-in requests were rejected (the API answered 401, and `/w` redirected to `/sign-in`). The cookies did arrive. Only the memoized identity was lost.

The mechanism was reproduced. React's `cache()` finds its store through react-server-dom's module-level `currentRequest` before it tries AsyncLocalStorage. When that variable stays on an old request inside a Workers isolate, every later request reuses the old request's cached result. That result is either `null` (signed out) or another user's identity. `sessionClaims` and `currentUserId` were both React `cache()` calls, so either outcome was possible, and the second is a data leak.

What makes `currentRequest` stay on an old request in production is not proven. We have not observed it in production code, and this decision does not claim a cause for it. The fix does not depend on the cause: it removes every path from React's request pointer to an identity.

## Decision

1. `apps/web/lib/requestCache.ts` adds `perRequest(fn)`, a memo with the call shape of React `cache()`. It is stored in a `WeakMap` keyed by the Cloudflare per-invocation `ExecutionContext` (`getCloudflareContext().ctx`), which OpenNext reads from its own AsyncLocalStorage (`runWithCloudflareRequestContext` in `@opennextjs/cloudflare`'s worker template runs every fetch inside `cloudflareContextALS.run({ env, ctx, cf }, handler)`). With no context (tests, build, `next dev`, which does not call `initOpenNextCloudflareForDev` here), there is no memo and `fn` simply runs. Arguments must be primitives and are keyed by type and value, so `"a","b"` and `"a\0b"` differ, and so do `null`, `undefined` and `"null"`; a call with an object argument is not memoized. An in-flight promise is shared. A rejected promise is dropped, so a failure is not replayed.
2. `sessionClaims` and `currentUserId` no longer use React `cache()`. Each call reads this request's own cookies and extracts the access token. A memo is reused only when it belongs to this context and to this exact token (the token is an argument of the memoized function). No reader can receive another token's result, even if the context were shared. No refresh happens in server components (decision 0788).
3. Every other React `cache()` under `apps/web/app` and `apps/web/lib` is now `perRequest`. The workspace vote page holds private data, so its memo is also keyed by the reader's user id. `generateMetadata` and the page still share one load per reader.
4. When an auth cookie is present and identity still ends up null, one `console.warn` per request names a short reason (`not-configured`, `malformed`, a verification failure, or `no-account`). It carries no token and no personal data.
5. The alert bell's client (`lib/inboxClient.ts`) sends a 401 again once, then reports failure. A failed mark-as-read now says "Could not save that change." with a "Try again" button, instead of silently reverting. The bell never navigates to sign-in itself. Marks are saved one at a time, in the order made, so the database ends where the screen does. A failed mark is kept per row; a newer choice on that row, or "Mark all read", replaces it, so "Try again" sends only current choices. When the saves finish after a failure or a retry, the list is read once. The save failure and the load failure each show with their own retry, whatever the list is doing.
6. `test/k925-request-cache.test.ts` fails if any file under `apps/web/app` or `apps/web/lib` imports `cache` from `react`.

## Consequence

A request's identity cannot depend on React's request pointer or on any earlier request. The cost is one memo lookup per call, and a second verification when a request carries two different tokens. A public page's shared loads are memoized only inside a Worker request; in tests and `next dev` each call runs, as it did when React's cache did nothing outside a render. It is still unknown why the pointer sticks, so the new warnings are how a recurrence shows up in the logs. Whether `ctx` is a distinct object for every invocation is a property of the Workers runtime, not of any file in `node_modules`; the identity memos do not rely on it, because they are keyed by token as well.
