# 0036 Purge cached public reads when an event is written

## Context

Technical spec section 17 says public pages are cached for 5 minutes, and the dispatcher purges a bill's, vote's, and person's URLs when it writes an event for them, so a new vote shows up within a minute. Decision 0035 caches shared public reads (not whole pages) in the Next.js data cache, stored in R2 by OpenNext, and left the purge as a follow-up. `revalidateTag` needs a tag cache on Workers, and the worker server needs a way to ask the web app to drop entries.

## Decision

- **Tag cache.** OpenNext uses the D1 tag cache (`d1NextTagCache`, binding `NEXT_TAG_CACHE_D1`, database `kestrel-next-tags`). `opennextjs-cloudflare deploy` creates its `revalidations` table. The database was created on the production Cloudflare account on 2026-11-21 (western North America), and its id is in `apps/web/wrangler.jsonc`.
- **Tags.** Shared reads carry `bill:<id>` (bill page), `vote:<id>` (roll call page), and `person:<id>` (person page), besides `shared`.
- **Jobs.** When the normalizer records an event, it queues a `purge_cache` job beside the `match_event` job in the same transaction (dedupe key `purge_cache:<event id>`). Each dispatcher pass (`python -m kestrel_ingest.alerts`, every minute) claims up to 500 due purge jobs and sends their event ids in one request. A failure retries like any job.
- **Request.** `POST {APP_URL}/api/cache/purge` with body `{"events":[...]}` (at most 1000) and the header `Kestrel-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256(CACHE_PURGE_SECRET, "kestrel-cache-purge:v1:" + t + "." + body)>`. The web app refuses a signature more than 300 seconds from its clock, so a captured request cannot be replayed later. It answers 503 when no secret is set and 401 for a bad signature.
- **Resolution.** The web app turns each event into tags: the event's bill, that bill's roll calls, and the people who sponsored it or cast a vote on it. It reads `core` through the public role and calls `revalidateTag` for each tag. The request carries only ids, so a forged body could at worst drop cache entries early, and the signature prevents even that.
- **Expiry.** A purge only makes fresh data show sooner, since every entry ends after 5 minutes anyway. A purge job still pending after 10 minutes is closed as done with the note `expired: the cache entry had already ended`. Without `APP_URL` or `CACHE_PURGE_SECRET` (local runs, tests), the pass sends nothing and expiry keeps the queue from growing.
- **Public route.** `/api/cache/purge` is a `route.public()` route, because the caller is the worker server, not a signed-in user. The signature is its authentication, and the public rate limit still applies.

## Consequence

- Two secrets must hold the same value: the Worker secret `CACHE_PURGE_SECRET` (`wrangler secret put CACHE_PURGE_SECRET`) and `CACHE_PURGE_SECRET` in `/etc/kestrel/worker.env`. Use 32 or more random characters, for example `openssl rand -hex 32`.
- Each colo's Cache API copy (`withRegionalCache`, short-lived mode) can serve an entry for up to a minute after a purge, which still meets the one-minute target.
- A new shared read that shows a bill, vote, or person must pass the matching tag, or a purge will not reach it.
