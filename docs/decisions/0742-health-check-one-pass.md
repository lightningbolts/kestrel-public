# 0742 The health check reads run history once

## Context

The five-minute health check repeatedly scanned materialized run history. Production plans on 2026-12-12 showed 1.89 million temporary pages read for 187 adapter keys in 37.3 seconds and another 213,000 pages for 53 bill jurisdictions in 6.3 seconds.

## Decision

Keep the snapshot aggregate and target union. Read the last two statuses, recent failures and last recorded error directly from live runs using an index on adapter, jurisdiction with null mapped to the empty string, and descending start time. Group bill runs once per jurisdiction and left join the two maxima to the targets. Only the latest fetch requires a successful or partial finish by the check time.

## Consequence

PostgreSQL can stop each ordered lookup once it finds enough matching rows. An adapter with no recorded error can still require a scan of its own live history. Targets without runs retain their empty or null results. The extra index costs storage and maintenance on live writes.

A second partial index, `runs_live_failures` (same key, `where kind = 'live' and status in ('failed', 'partial')`), serves `recent_failures` and `last_error`. Without it, `last_error` for an adapter that has never failed walks its whole live history through `runs_live_health` with a heap fetch per row (found in the Neon review). Both indexes are small: `ingest.runs` holds about 250,000 rows.
