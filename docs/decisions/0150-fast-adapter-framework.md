# 0150: The shared fast adapter framework

- Task: K-105
- Date: 2026-11-26
- Builds on: decision 0149 (fast adapter survey, section 1), 0014 (source precedence), 0020
  (the Washington live runner), 0079 (shared pacing)

## Context

Decision 0149 ranks 45 fast adapters and lists rules that every one of them follows. Washington's
live runner already held most of those rules in its own module. Without a shared copy, each new
adapter would copy that module, and the copies would drift apart. Texas and Connecticut publish
over anonymous FTP, which `PoliteClient` cannot fetch. Several large files (New Jersey's 175 MB
zip, Kansas's bill status dump, Maryland's `legislation.json`) are cheap to poll only with a
conditional GET.

## Decision

1. **`kestrel_ingest/fast/live.py`** holds the parts of a live runner that do not depend on the
   source:
   - `local_today`, plus `in_session` and `is_due` (run on every start while a dated session
     covers today, else once a day; decision 0107 for a parent session with dated children)
   - `CountingClient`, `get_part` and `FetchFailed`
   - `fetch_if_changed`, which keeps each URL's ETag and Last-Modified in the adapter's cursor
   - `run_cycle`, which starts the run, calls the adapter's work, and closes the run as failed
     (and re-raises), partial or succeeded
   - `main`, the shared command line, which needs the rule 13 User-Agent before it starts

   An adapter's own `live.py` keeps its change list, its cursor's shape and its choice of what to
   fetch. The Washington runner now runs on these parts, and its tests pass unchanged.
2. **`kestrel_ingest/fast/registry.py`** lists every fast adapter: its source, jurisdiction,
   freshness target, whether the target applies only in session, and its runner module.
   - `pipeline.precedence.PRIMARY_SOURCE` is built from this list, so a new adapter becomes its
     state's primary source in one place.
   - Tests fail until a migration and `schema.sql` add the adapter's `ingest.freshness_targets`
     row, and until `infra/cron/crontab` has its line.
   - Washington's row already exists, so K-105 adds no migration.
3. **`PoliteClient`**:
   - `get(url, etag=..., last_modified=...)` sends If-None-Match and If-Modified-Since. A 304
     comes back as a `Response` with an empty body and the validators it was sent.
   - `head(url)` sends a HEAD.
   - `Response` gains `etag` and `last_modified`, both optional, so existing callers are unchanged.
4. **`FtpClient`** fetches `ftp://` URLs with the same per-host pacing as `PoliteClient` (the
   shared database slot or file lock, decisions 0046 and 0079).
   - FTP has no User-Agent header and no robots.txt. The client logs in anonymously with the
     rule 13 contact address as the password, and sends the full User-Agent string with `CLNT`;
     servers that refuse `CLNT` are ignored.
   - With `last_modified` (an earlier MDTM time), an unchanged file costs one MDTM and answers
     304.
   - The login and each command count as one paced request.
5. **The test kit** (`services/ingest/tests/fast/kit.py`) gives each adapter's four required
   tests the same shape:
   - `ReplayHttp` answers only recorded URLs and honors conditional GETs.
   - `FakeFtp` is an in-memory FTP server.
   - `assert_silent_backfill`, `assert_idempotent` and `assert_changes` check what a run wrote.

   A toy adapter in `tests/fast/test_k105_framework.py` uses every shared part. Its payloads are
   hand-written because it tests the framework, not a source; each real adapter records its own
   fixtures (rule 14).

## Consequences

- A new fast adapter writes only its change list, its parser and its cursor. Its PR adds one
  registry entry, a freshness target migration, the matching `schema.sql` and spec section 5
  lines, and a cron line. The cron line is committed but not deployed until the owner says so
  (decision 0149).
- Several sources answer 304 for an unchanged file: New Jersey's zip, the Kansas dump,
  Maryland's JSON and the New Hampshire text files. Polling those costs no body and writes no raw
  object, because there is nothing new to store.
- The Congress runners and the roll call runners (AR, MA, MN, NJ, VT) keep their own command
  lines for now. Moving them is not part of K-105.
