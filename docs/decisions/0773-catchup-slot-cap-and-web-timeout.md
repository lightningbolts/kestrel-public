# 0773 Cap catch-up slots at 2 and restore 5 s web statement timeout

- Date: 2026-12-15
- Task: K-863
- Builds on: decisions 0388 (worker slot limiter), 0500 (web query statement timeout), 0772 (backfill throttling)

## Context

Live production `pg_stat_activity` on 2026-12-15 showed 26 active writer sessions stalled on `IO | DataFileRead` (`text.embeddings`, `text.worker` writing `core.bill_minhash`/`core.related_bills`, `text.search_index` writing `core.bill_text_search`, and `kestrel_ml.dashboards`). Because `KC_LONG_SLOTS` defaulted to `7`, up to seven heavy catch-up jobs ran simultaneously on Supabase Small compute, saturating disk IOPS and pushing routine web reads past the 2-second `statement_timeout` into HTTP 500 error pages.

## Decision

1. **Lower `KC_LONG_SLOTS` default from `7` to `2`** in `infra/worker/slot.sh`. At most two catch-up jobs run concurrently on the worker server, leaving disk IOPS headroom for live pollers and web reads.
2. **Restore `STATEMENT_TIMEOUT` from `"2s"` to `"5s"`** in `apps/web/lib/db/index.ts` (matching decision 0500's original ceiling), updating `apps/web/test/k430-statement-timeout.test.ts` accordingly.

## Consequence

- Heavy catch-up jobs serialize to at most two concurrent workers on `kestrel-1`, reducing peak disk I/O contention.
- Brief background I/O spikes slow a web read down instead of turning it into an HTTP 500 page or failed alert bell load.
