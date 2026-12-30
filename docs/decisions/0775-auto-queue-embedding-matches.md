# 0775 Automatically queue embedding matches once vector backfill drains

- Date: 2026-12-15
- Task: K-865
- Builds on: decisions 0765 (policy embeddings), 0774 (two-phase backfill embeddings)

## Context

Decision 0774 added `--backfill-embed-only` and `--queue-matches`, requiring a manual `--queue-matches` command once the `embed_bill` backlog drained. In addition, checking `not exists (select 1 from ml.policy_matches ...)` could not distinguish an unmatched bill from a bill that legitimately had zero matches above the 0.85 cosine threshold, which prevented safe automatic re-queuing on cron.

## Decision

1. **Add `matched_at timestamptz` and partial index `bill_embeddings_unmatched (bill_id) where matched_at is null`** to `ml.bill_embeddings` (Alembic revision `k865_embed_matched_at`, updated in `packages/schema/schema.sql`).
2. **Stamp `matched_at` in `embeddings.process`:** inserting or updating a vector clears `matched_at = null`; running `_MATCH` sets `matched_at = now()` in the same transaction.
3. **Auto-queue on cron drain:** when `kestrel_ingest.text.embeddings --backfill-embed-only` processes fewer than `--limit` jobs and no `embed_bill` jobs remain `pending` or `running`, it automatically calls `auto_queue_matches_if_drained(ml, limit=args.limit)` to queue the next batch of `policy_recheck` jobs from `bill_embeddings_unmatched` (and runs them immediately if the pass was otherwise empty).

## Consequence

- The two-phase backfill transitions from vector embedding to HNSW policy matching completely automatically on `kestrel-1`'s cron, with no manual intervention and no infinite re-queuing of zero-match bills.
- Adding a nullable column with no default is metadata-only in Postgres 17, and `bill_embeddings_unmatched` keeps unmatched lookups indexed.
