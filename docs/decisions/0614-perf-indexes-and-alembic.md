# 0614 Hot-path performance indexes via transactional Alembic migrations

- Date: 2026-12-06
- Task: K-579 (PERF-06).

## Context

The 2026-12-05 performance audit identified six missing indexes on `core` and `ingest` tables
causing sequential scans on active ingest and query paths:

- `ingest.raw_objects (id) where source = 'govinfo-billstatus' and http_status = 200` (`fiscal/cbo.py`)
- `core.summaries (compare_to_version_id) where compare_to_version_id is not null` (`pipeline/commit.py`)
- `core.bill_topics (topic_id, bill_id)`
- `core.testimony (hearing_item_id)` (`testimony/store.py`, `insights/allies.py`)
- `core.lobby_bill_links (bill_id)` (`merge_carryover.py`)
- `core.lda_filings (client_id, period_start)` (`lobbying/lda_store.py`)

## Decision

Add all six indexes in Alembic revision `k579_perf_indexes` using standard `CREATE INDEX` inside
Alembic's transactional runner, matching all 149 existing revisions and keeping `packages/schema/schema.sql`
identical for `scripts/db/schema-drift.sh`. `CREATE INDEX CONCURRENTLY` cannot run inside a
transaction block; if a future index on a multi-million-row table requires zero write locking in
production, it will be pre-created out-of-band with `CREATE INDEX CONCURRENTLY IF NOT EXISTS`
before the migration runs.

## Consequences

- `scripts/db/schema-drift.sh` and `scripts/db/schema-test.sh` continue to pass unchanged.
- Daily `fiscal.cbo`, `testimony`, `lobbying`, and `pipeline/commit` queries switch from sequential
  scans to index scans.
