# 0037 Speed up public pages

## Context

On 2026-11-21 the live site answered public pages in 0.6 to 1.0 seconds to first byte, and about a third of a short run of requests from one address got a 429. Three causes:

- **Prefetches used up the rate limit.** The middleware applies the public limit (120 a minute per IP, decision 0006) to every request. Next.js prefetches each `<Link>` in view, and `/bills` alone has 50 bill links. Cloudflare's speculation rules (`speculation-rules: /cdn-cgi/speculation`) prefetch documents as well. One or two page views used up the minute, and the next click got a 429.
- **Every query crossed the country.** The Worker ran in the visitor's colo, and the database is in Supabase us-east-2 (decision 0022). `asUser` sent `begin`, `set_config`, each query in turn, and `commit`, at about 60 to 70 ms each from the west coast.
- **Busy pages skipped the shared cache.** `/bills`, `/hearings`, and `/civic` read the database on every view (decision 0035 covered the others).

## Decision

- **Prefetch bucket.** A request with `next-router-prefetch`, or with `Sec-Purpose` or `Purpose` naming a prefetch or prerender (`isPrefetch` in `apps/web/lib/route.ts`), counts against its own limit: 600 a minute per IP on public routes, or per user when signed in (binding `PREFETCH_RATE_LIMITER`, namespace 1003). The session check is unchanged. A client can set the headers itself; that only moves it to the other bucket, so one address gets at most 720 public requests a minute in all.
- **Placement.** The Worker runs in `aws:us-east-2` (`"placement": { "mode": "targeted" }` in `apps/web/wrangler.jsonc`), next to the database.
- **One round trip to start a transaction.** `asUser` sends `begin` and `select set_config('app.user_id', <literal>, true)` as one simple-protocol query, with the id escaped by `pg`'s `escapeLiteral`. The setting is still local to the transaction (rule 15).
- **Shared cache.** `/bills` without search words, `/hearings`, and `/civic` read through `sharedRead`, keyed by their state and page. Keys use only well-formed inputs, so junk query strings do not make new entries. Searches still go to the database. These entries carry no bill tags, so they refresh within 5 minutes (spec section 17).

## Consequence

- Cache hits now pay one trip from the visitor to Ohio. The D1 tag cache is in western North America (decision 0036), so each shared read also pays one trip from Ohio to D1. A miss still saves many round trips. If cached pages feel slow in the east, move the tag database or turn on D1 read replication.
- Cloudflare's Speed Brain (the zone setting that sends the speculation rules) stays on. Its prefetches render whole pages and now count against the prefetch bucket. Turn it off for the zone if those renders cost too much.
- Other large costs are still there: `/bills` sends about 116 KB of HTML, a Google Fonts stylesheet blocks the first paint, and a signed-in page makes an `app.sign_in` call on every view.
