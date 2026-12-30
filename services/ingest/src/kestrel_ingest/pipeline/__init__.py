"""The five ingestion steps shared by every source (spec section 5).

1. Fetch: the adapter downloads a payload; `store_raw` writes it to object storage and
   `ingest.raw_objects` before anything parses it.
2. Parse: the adapter returns `BillSnapshot`s.
3. Normalize: `normalize.normalize` and `normalize.content_hash`.
4. Diff and commit: `commit.commit_snapshot`, one transaction per bill, events only through
   `core.record_event()`.
5. Enqueue follow-up jobs: `commit` queues a text fetch for each new version, and a
   `match_event` job (the alert dispatcher, K-08) for each new event, in the same transaction.
"""
