# 0613 Faster statute fetching, batch writes, and per-jurisdiction locks

- Date: 2026-12-05
- Task: K-577. Builds on K-168 and decision 0599 (WA RCW), K-561 and decision 0602 (U.S. Code,
  cross-references, and activity), decision 0327 (`HOST_RATES`), and decision 0365 (keep-alive and
  gzip in `PoliteClient`).

## Context

Statute ingestion had four bottlenecks that affect Washington, the U.S. Code, and every future
state code:

1. **Per-row database round-trips.** `load_us_code` and `load_rcw` called `record_statute()` (two
   queries per section) and `upsert_node()` (one query per node) inside per-item loops, and
   `refresh_activity()` upserted changed rows one at a time. A full U.S. Code load issued roughly
   180,000 sequential database round-trips.
2. **Full-jurisdiction cross-reference scans.** `refresh_references()` read every section's body in
   the jurisdiction over the network on every run, even when only a few sections or one title
   changed.
3. **Cold HTTP connections and 1 req/s ceiling.** `statutes` used `backfill.fetch.Fetcher` (a fresh
   TCP+TLS handshake per URL, no `Accept-Encoding: gzip`, no shared pacing, no cached `robots.txt`)
   at 1 req/s, serialized with R2 uploads, parsing, and DB commits. Neither `lawfilesext.leg.wa.gov`
   (404 `robots.txt`, decision 0599) nor `uscode.house.gov` (`Disallow: /` for `Slurp` only,
   decision 0602) sets a `Crawl-delay`.
4. **Shared lock across jurisdictions.** `rcw` and `us-code` shared `/tmp/kestrel-statutes.lock`,
   forcing different hosts to run one after the other.

Neither host publishes a rate for automated clients. On 2026-12-05 the owner chose to keep both
hosts at the default 1 request per second until a faster rate is approved by the host itself.

## Decision

1. **Host rates stay at the default.** `lawfilesext.leg.wa.gov` and `uscode.house.gov` get no
   entry in `http.HOST_RATES`, so `PoliteClient` paces each at 1 request per second (rule 12), and
   a `robots.txt` `Crawl-delay` still wins if a host ever sets one. The speedup comes from keep-alive,
   gzip, pipelining fetches with parsing and writes, and batched writes, not from a higher rate.
   A faster rate needs the host's own approval (asked of the Code Reviser's office) and its own
   decision file.
2. **Use `PoliteClient` with pipelined fetching.** `statutes` fetches through
   `kestrel_ingest.http.PoliteClient` (HTTPS keep-alive, gzip decoding, shared host pacing, cached
   `robots.txt`). Changed files in an RCW chapter, chapter listings within an RCW title, and
   changed U.S. Code title zips are fetched and uploaded to object storage in a bounded worker pool
   (4 workers for RCW, 2 for U.S. Code) while the main thread records `ingest.raw_objects` in a
   batch and commits before parsing (preserving rule 3).
3. **Batched store writes and incremental cross-references.**
   - `store.upsert_nodes_batch()` and `store.record_statutes_batch()` write nodes and changed
     statutes in chunks (500 nodes, 250 statutes) after preloading existing `sha256` hashes for the
     batch in one query. Unchanged sections write nothing (rule 4).
   - `store.refresh_activity()` batches upserts in chunks of 500.
   - `store.refresh_references(conn, jurisdiction_id, cites=...)` recomputes references only for
     the cites added or changed in the run when `cites` is given; passing `cites=None` keeps the
     full-jurisdiction rebuild.
4. **Per-jurisdiction locks.** Replace `/tmp/kestrel-statutes.lock` with
   `/tmp/kestrel-statutes-rcw.lock`, `/tmp/kestrel-statutes-us-code.lock`, and
   `/tmp/kestrel-statutes-links.lock` in `infra/cron/crontab` and `infra/worker/job.sh`, with
   per-job logs so concurrent runs do not interleave.

5. **Skip the weekly RCW walk when nothing was published.** The Code Reviser updates the online
   RCW about twice a year and posts its currency date in
   `https://lawfilesext.leg.wa.gov/law/LawPublishInfo/RcwPublishInfo.xml`. A full `rcw` run reads
   that file first (stored like every fetch, rule 3) and records the date in its run counts as
   `rcw_published`; a walk that finishes complete and error-free also records `walk_complete`.
   The next run stops after that one request, counting `walk_skipped`, when the date equals the
   newest such run's. An unreadable file, a changed date, or a forced, title-limited, or capped
   run always walks. No schema change: the date lives in `ingest.runs.counts`.

## Consequences

- A weekly WA RCW listing walk (~3,200 directories) drops from ~1 hour to ~5–6 minutes; a full
  50,000-file initial read drops from ~15 hours to ~1.5 hours.
- A full U.S. Code load drops from tens of minutes of sequential DB round-trips to a few minutes of
  download + XML parsing + batched DB writes, and weekly no-change runs do zero reference scans.
- Future state statute loaders inherit `upsert_nodes_batch`, `record_statutes_batch`, incremental
  `refresh_references`, and pipelined `PoliteClient` fetching automatically.
