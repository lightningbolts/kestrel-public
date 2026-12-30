# 0262 MCP server: choices made while building it

Date: 2026-11-27

Task: K-160. Builds on decisions 0035 and 0157.

## Context

Decision 0157 and the owner's answers set what the MCP server does. Building it raised questions neither answers: how one binding gives two rate limits, where a grant's audit row goes when the log is per workspace, what "the database health check" measures, and what `source` holds when the web role cannot read `ingest.raw_objects`.

## Decision

1. **Two rate-limit bindings.** Workers rate limits take one limit per binding, so "`MCP_RATE_LIMITER`, 60 a minute paid and 20 free" is two bindings in `apps/web/wrangler.jsonc`: `MCP_RATE_LIMITER` (namespace 1004, 60 a minute) for paid calls and `MCP_FREE_RATE_LIMITER` (namespace 1005, 20 a minute) for free calls, both keyed by the `app.users` id. `next dev` and tests use an in-memory limiter with the same limits.
2. **`/mcp` is a bearer route.** The middleware gate passes `/mcp` only with an `Authorization: Bearer` header or a CORS preflight, and otherwise answers 401 with `WWW-Authenticate: Bearer realm="OAuth", resource_metadata="<origin>/.well-known/oauth-protected-resource/mcp"`. A session cookie alone gets 401 too, so a browser session can never call a tool. Every bearer request also counts against the per-IP public limit (120 a minute), so bad or revoked tokens cannot make unbounded KV reads; the per-user tool limits apply once the token checks out. The OAuth provider checks the token itself before the handler runs. `BEARER_ROUTES` in `apps/web/lib/route.ts` lists the route, and the auth sweep checks it.
3. **Public routes.** `/.well-known/oauth-authorization-server`, `/.well-known/oauth-protected-resource/[[...rest]]` (RFC 9728 puts the metadata for `/mcp` at `/.well-known/oauth-protected-resource/mcp`), `/oauth/token`, and `/oauth/register` go through `public()`, because an assistant calls them before it has a token. The approval page `/oauth/authorize` and the account page `/account` need a session.
4. **Grant audit rows.** `app.audit_log` rows belong to a workspace, but a grant belongs to the user. A grant and a revoke each write one row (`mcp.connected` or `mcp.revoked`, target type `mcp_grant`, the grant id, and the client's name) in every workspace the user belongs to. A user with no workspace gets their personal workspace first, the same way the first Track does (`apps/web/lib/data/personal.ts`).
5. **Connected assistants live on `/account`.** The settings pages are per workspace, and a grant is not, so a new account page lists the grants, each with Revoke. The account bar links to it.
6. **The database health check is a timed query.** No load signal existed, so the check runs `select 1` and calls the database busy when it fails or takes over 750 ms. The answer is kept in KV for 60 seconds, so at most one probe runs a minute.
7. **The tier is cached in KV for 5 minutes.** The tier is the highest `plan` across the user's non-guest memberships. Caching it means a free call answered from the shared cache reads no database at all. A plan change reaches the MCP server within 5 minutes.
8. **KV counts are close, not exact.** KV has no atomic increment and accepts about one write a second per key. The per-user daily count is one key, and each daily total is split over 8 keys. Two calls at the same moment can count as one, so a user can go a few calls past a cap. The caps guard against bulk copying, and a few calls more do no harm. Counts are kept 3 days. A count that KV refuses is logged and dropped: the caller still gets the result. The free total is summed at most once a minute per isolate.
9. **`source` and `as_of` follow the bill pages.** The web role reads `ingest.runs` but not `ingest.raw_objects`, and widening that grant is not needed. `as_of` is the latest successful run of the adapter that last wrote the row, as `billDetail` shows it. `source` is the official URL where `core` holds one (a bill version's `url`, for `get_bill_text`) and otherwise the Kestrel page for the bill, vote, or list, which links the official record. `get_bill` also returns `adapter` and each version's official `url`.
10. **The `cloudflare:workers` import.** The OAuth provider imports `WorkerEntrypoint` from `cloudflare:workers`, which only the Workers runtime resolves. Kestrel never passes an entrypoint class, so `apps/web/lib/mcp/workers-stub.ts` stands in for it in the Next.js build (`next.config.ts`) and in tests (`vitest.config.ts`).
11. **KV namespaces are provisioned automatically.** `OAUTH_KV` and `MCP_USAGE` are declared without ids, and Wrangler creates them on the first deploy. `next dev` and tests use in-memory namespaces.
12. **The token endpoint retries once.** An assistant that trades its code right after approval can hit the KV limit of one write a second on the grant, and the provider answers 429 without spending the code. `/oauth/token` waits 1.1 seconds and sends the same request once more.
13. **Batches for 2025-03-26 clients.** That protocol version allows a JSON-RPC batch in one POST, and its requests carry no `MCP-Protocol-Version` header. A batch with no header or with that version gets an array of replies, or 202 when it holds only notifications. A batch under a later version gets 400.
14. **Revocation takes up to a minute.** KV reads are eventually consistent, so a revoked token can still pass in another location for about 60 seconds. The account page says so, and an access token expires within an hour in any case.
15. **The approval page warns about the name.** A client registers itself and picks its own name, so the page says Kestrel has not checked the name, shows the redirect host large, and asks the user to connect only if they just started it from their assistant.
16. **Bill text pages use the text's own offsets.** `get_bill_text` slices exactly `[start, end)` in `char_start` and `char_end` coordinates, filling any gap between sections with newlines, so `next_start` continues with no character skipped or repeated.

## Consequence

- Raising either rate limit means editing `wrangler.jsonc`, not code.
- An owner of several workspaces sees a connection in each workspace's audit log, which is noisier but never hides one.
- A slow database turns free calls away for up to a minute after it recovers.
- A revoked assistant can keep reading for up to a minute.
- Caps can be passed by a few calls under concurrency, and the health page counts are approximate. If exact counts are ever needed, they move to a Durable Object.
- If the web role is later allowed to read the fetch URLs in `ingest.raw_objects`, `source` can point straight at the official record without changing the result shape.
