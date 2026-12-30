# 0288 The cache warmer runs every 30 minutes and stops when the site is under strain

- Date: 2026-11-28
- Task: K-204
- Changes: decision 0276

## Context

Decision 0276 opens about 220 public pages every 15 minutes so no shared cache entry passes its 1-hour stale limit. On 2026-11-28 from about 11:30Z the production database (Supabase Micro) was disk-starved: single-row writes took 50 to 70 seconds and Supavisor turned connections away after 15 seconds. The owner was the site's only user, but the slowest statements in the Postgres log were the web app's own reads behind `/votes?state=`, `/bills?state=` and the people pages. Those were the warmer's pages. Each run opened about 70 pages: 18 took 15 to 20 seconds and 18 failed. Every failed page left a database read running up to the 2-minute statement timeout, and the next run started 15 minutes later before the database recovered. The warmer kept the database pinned, and the home page answered 500 for more than five hours.

## Decision

- A page that fails or takes over 5 seconds is a sign of strain (a normal background refresh is answered from the cache in well under a second; a cold read takes 2 to 5 seconds). After 3 such pages the run stops and leaves the rest. The summary line says it stopped for strain.
- The warmer runs every 30 minutes (`4,34`) instead of every 15. A page opened every 30 minutes still never passes its 1-hour stale limit, and the steady load is half that of decision 0276.

## Consequence

- While the database is struggling, a run adds at most 3 slow reads and then stops, instead of about 70.
- A list page's data can be up to about 35 minutes old before its refresh, instead of about 20.
- A run that stops for strain leaves later pages unwarmed until a run gets through; their first reader pays a cold read.
