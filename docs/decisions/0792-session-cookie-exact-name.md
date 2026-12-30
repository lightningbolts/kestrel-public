# 0792: Find the session cookie by its exact name

## Context

K-887 (decision 0788) made server components read the access token straight from the session cookie instead of through the Supabase client. The helper picked the first cookie whose name started with `sb-` and contained `-auth-token`. A browser that has started sign-in more than once keeps PKCE leftovers such as `sb-<ref>-auth-token-flow-<id>-code-verifier`, which match that test. In production the helper read a verifier instead of the session, so a signed-in reader was treated as signed out on every page and API call.

## Decision

The session cookie is `sb-<ref>-auth-token` or one of its `sb-<ref>-auth-token.N` chunks, matched exactly. Any other `sb-` cookie is ignored.

## Consequence

Readers with leftover code-verifier cookies stay signed in. `test/k887-cookie-key.test.ts` covers chunked and unchunked sessions with verifier cookies present.
