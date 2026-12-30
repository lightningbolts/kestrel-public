# 0774 Two-phase backfill embeddings (`--backfill-embed-only` and `--queue-matches`)

- Date: 2026-12-15
- Task: K-864
- Builds on: decisions 0765 (policy embeddings), 0772 (backfill throttling)

## Context

Each `embed_bill` job previously both inserted a vector into `ml.bill_embeddings` (updating the HNSW index) and immediately ran two `hnsw.iterative_scan` lateral joins (`_MATCH`) against `core.bills` and `core.related_bills`. During a large backfill, matching against a partially populated index doubles per-bill disk I/O on Supabase Small compute without final-corpus recall.

## Decision

1. **`--backfill-embed-only` in `kestrel_ingest.text.embeddings`:** For backfill-priority jobs (`priority >= 8`), `process(..., embed_only=True)` computes and upserts `ml.bill_embeddings` and commits without running `_MATCH` or queuing `policy_recheck`. Live bills (`priority < 8`) continue to embed and match immediately.
2. **`--queue-matches` in `kestrel_ingest.text.embeddings`:** Queues `policy_recheck` jobs at backfill priority for bills in `ml.bill_embeddings` at `MODEL_VERSION` that have no `ml.policy_matches` rows yet, so the matching pass runs cleanly once vector backfill completes.
3. **Crontab:** `infra/cron/crontab` runs `kestrel_ingest.text.embeddings` with `--limit 400 --pause 0.25 --backfill-embed-only`.

## Consequence

- Bulk embedding backfills cut per-bill Postgres disk I/O roughly in half while keeping live bill matches real-time.
- Once vector backfill finishes, `python -m kestrel_ingest.text.embeddings --queue-matches --limit 0` queues the matching pass cleanly against the complete HNSW index.
