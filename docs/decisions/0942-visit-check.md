# 0942 A visitor that keeps no cookie does not reach the database

- Date: 2026-12-25
- Task: K-1084. Builds on decisions 0006 (rate limits), 0473 (edge cache) and 0833 (30 connections).

## Context

On 2026-12-25 the live site stalled for minutes at a time: a page that reads the database took 15 to
30 seconds or failed, for signed-in readers too, while a page that reads none took 0.1 to 0.2 seconds. The
Worker log said "Timed out while waiting for an open slot in the pool". In one 45-second sample there were
422 requests from 418 addresses in 66 countries, nearly all for single law, rule, and bill pages, and
only 2 from crawlers Cloudflare had verified. 146 of them failed. The limit per address (decision 0006)
does nothing against a visitor whose address changes each time. Most requests named a Kestrel page as the
one they came from, yet in a second sample none of 273 carried a cookie, which no browser would do.

## Decision

- A signed-out visit to one law, rule, or bill page (`/law/...`, `/rules/...`, `/bills/...`) needs the
  cookie `kestrel_visit`. A visit without it is sent back to the same address once, with the cookie. A
  browser returns with it, with scripts off too, and gets the page at its usual address.
- A visitor that returns without the cookie gets a short 403 page. The check runs at the Worker's entry,
  before the app, the edge cache, and the database.
- Every page sets the cookie, so a reader who starts anywhere else on the site is never sent back.
- Not checked: signed-in readers, crawlers Cloudflare has verified by address, subscribed calendars
  (`/ics`), moves inside the app, and Kestrel's own page warmers.
- The cookie holds `1` for everyone. It identifies nobody, and the privacy policy lists it.

## Consequence

- A reader who blocks every cookie cannot open these pages while signed out.
- A crawler that Cloudflare has not verified and that keeps no cookies cannot read them either.
- A scraper that keeps cookies gets through. If one does, Cloudflare's own check on these paths is the
  next step, then a separate set of connections for signed-in readers.
