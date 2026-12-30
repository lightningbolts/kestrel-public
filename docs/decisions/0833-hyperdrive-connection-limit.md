# 0833 Hyperdrive opens fewer connections than the pooler allows

- Date: 2026-12-21
- Task: K-925

## Context

Signed-in pages failed with HTTP 500 in short bursts: 22 of 108 requests sent 36 at a time. The
Worker log said `EMAXCONNSESSION: max clients are limited to pool_size: 40`. Hyperdrive uses the
Supabase session pooler (decision 0031), which allows 40 connections per login role, but both
Hyperdrive configs still had the default limit of 60. `kestrel_web` held all 40, 38 of them idle, so
Hyperdrive tried to open more and the pooler refused.

## Decision

- `kestrel-web` may open 30 connections and `kestrel-billing` 5. The limit is soft, so it stays well
  under 40. Postgres allows 90 in all, and the ingest jobs need their share.
- `scripts/deploy/hyperdrive-limits.sh` sets both after each web deploy and checks that query caching
  is still off.

## Consequence

- In a busy moment a request waits for a free connection instead of failing.
- If the pooler's size changes, change the limits here too.
- If the deploy token has no Hyperdrive rights, the step warns and the limits stay as they were.
