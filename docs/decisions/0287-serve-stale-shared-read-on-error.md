# 0287 A shared read past its stale limit falls back to its stored entry when the database fails

- Date: 2026-11-28
- Task: K-203

## Context

From about 11:30Z on 2026-11-28 the public home page answered 500 after about 140 seconds, or not at all, while `/dashboards` and `/legislators` answered in under a second. The production database (Supabase Micro) was saturated by the California text backfill and the hourly jobs: Supavisor logged hundreds of `ECHECKOUTTIMEOUT` checkouts every 15 minutes, and Postgres logged about 40 statement timeouts every 15 minutes.

The home page reads only untagged shared reads (national actions, hearings, floor votes). Decision 0062 serves such an entry while it refreshes in the background for up to `STALE_UNTAGGED` (1 hour), then reads it directly. Once the background refresh had failed for an hour, every visit made the direct read, which hit the 2-minute statement timeout and threw, so the page failed. Because a direct read does not write the cache, every visit repeated it, which added to the load.

## Decision

When the direct read of an entry past its stale limit throws, `sharedRead` serves the stored entry instead, and logs a warning naming the key and the time the entry was read. A stored miss, or an entry without a read time, has nothing to show, so its error still stands. Every panel already shows the as-of time that came with its data (AGENTS.md section 8), so the reader can see that the figures are old.

## Consequence

During a database outage, pages show their last good figures with their real as-of time instead of an error. The promise in decision 0062 that no reader sees data older than the stale limit now holds only while the database answers. Nothing else changes while the database is healthy.
