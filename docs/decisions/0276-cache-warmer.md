# 0276 A cache warmer keeps the public pages' shared entries inside their stale limit

- Date: 2026-11-27
- Task: K-189

## Context

The owner asked that every action on the site take under a second. Decision 0062 serves a shared cache entry past its 5-minute TTL while it refreshes in the background, but only up to its stale limit: 1 hour for lists and dashboards and 24 hours for a bill, a vote, or a person. Past that limit the reader waits for the full database read. Traffic is light, so many of the 53 legislatures' list pages go more than an hour without a reader. A cold `/bills?state=xx` took 1.5 to 3.9 seconds and `/dashboards` 5.3 seconds (curl, 2026-11-27).

The owner declined a larger Supabase compute size for now (until the first enterprise contract), so the database stays on Micro: 1 GB of memory, 256 MB of shared buffers, 60 connections, 52 of them often in use.

## Decision

- A worker job, `python -m kestrel_ingest.warm`, runs every 15 minutes from the worker crontab (`4-59/15`, under its own `flock`). It opens:
  - the sitemap's sections that read the database (`/`, `/people`, `/bills`, `/hearings`, `/votes`, `/executive-orders`, `/dashboards`, `/civic`), and
  - for each of the 52 legislatures in `kestrel_ingest.openstates.jurisdictions` and Congress (`us`): `/bills?state=`, `/votes?state=`, `/people?leg=`, and `/dashboards/<abbr>`.
- That is 220 pages, one a second: about 4 minutes a run. A request for a stale entry is answered from the cache and starts its refresh (decision 0062), so the next reader gets a fresh entry. A run stops after 13 minutes and leaves the rest to the next run.
- It sends the rule 13 User-Agent and obeys the site's `robots.txt`. At 60 requests a minute it stays under the public rate limit of 120 a minute per IP (decision 0037).
- **It opens no database connection.** The job spaces its own requests, one a second, and builds its `PoliteClient` with `min_interval=0`, so the client reserves no slot in `ingest.host_pacing` (decision 0079). No other Kestrel job fetches the site, and the normalizer's pool on the archbox stand-in is already full. Spacing in the job also keeps the wait out of each page's time: a page that takes more than a second is logged as a full database read.
- Without `APP_URL` it sends nothing, like the cache purge (decision 0036).
- **Left out on purpose:**
  - Record pages (a bill, a vote, a person). There are too many, they have a 24-hour stale limit, and events purge them anyway.
  - Filtered views beyond one legislature, and pages past the first. A reader's other filters still pay a cold read the first time in an hour.

## Consequence

- A reader who opens a legislature's default list or dashboard gets a cache hit (40 to 250 ms to the first byte, decision 0062), and the data is at most about 20 minutes old instead of up to an hour.
- The database refreshes about 220 entries every 15 minutes, whether or not anyone reads them. That is a steady background load in place of the bursts readers caused. Once the slow reads behind `/votes` and `/dashboards` are precomputed, each refresh is small.
- The cache is in R2, shared by every Cloudflare location, so one warmer covers readers everywhere. Each location's own short-lived edge copy is not warmed.
- On the archbox stand-in (while Kestrel-1 is down), the job runs as a `kc-warm` timer outside `kc-slot`, because it holds no database slot.
