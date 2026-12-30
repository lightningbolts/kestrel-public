# 0365 Connection reuse: hold a connection only while it costs something

- Date: 2026-11-29
- Task: K-287. Follows decisions 0079 (shared pacing), 0310 (leased connections), 0314 (robots.txt by RFC 9309), 0328 (the schema guard), 0340 (the transaction pooler) and 0364 (fast bill writes).

## Context

Neon reviewed the ingest service for wasted connections on 2026-11-29. Every claim below was checked against the code before it was fixed.

- **Database reconnects.** `LeasedConnection` closed its connection whenever a request took longer than its 2-second grace. That made sense on the session pooler, where an idle client holds a server connection. On the transaction pooler (port 6543), an idle client holds nothing, so the close only meant a new TCP, TLS and pooler handshake before the next write. Nebraska (`Crawl-delay: 3`) made 95 connects in one run this way, and North Carolina (`Crawl-delay: 2`, plus the 0.25-second pad) made 32.
- **Pacing.** Every reserved slot was padded by a fixed 0.25 seconds, so 1 request a second became 0.8. The pacing connection was closed after 5 seconds idle, even on the transaction pooler. A single client lock was held through `time.sleep`, so a thread waiting out Vermont's 30-second delay held up threads for every other host.
- **robots.txt** was fetched again by every process start. That is one more paced request per host per start: 3 to 30 seconds on a host with a Crawl-delay.
- **HTTP connections.** `urllib.request.urlopen` opens a new connection for each request and sends `Connection: close`. `R2RawStore.put` paid that twice per payload, once for its HEAD and once for its PUT.
- **`store_raw`** already uploaded every part before its one insert (K-286, decision 0364). The upload loop opens no transaction. A test now pins that order.
- **Startup.** `run.sh` started a second `uv run python` for the schema guard on every start, and that process opened a database connection. The job then ran `git rev-parse` for `code_version`, because nothing set `KESTREL_CODE_VERSION`. `start_run` took 6 round trips: the insert, a commit, then a savepoint, an update with the host and process id, the savepoint release, and a second commit. `KESTREL_POOL_MODE=transaction` was set only in the archbox's slot config, not in `run.sh`.

## Decision

1. **A lease on the transaction pooler keeps its connection through network waits.** `db.connect` marks each connection `transaction_pooled` (`db.on_transaction_pooler`: a `*.pooler.supabase.com` host on port 6543, reached directly or through `KESTREL_POOL_MODE=transaction`). On such a connection, `LeasedConnection.waiting()` starts no release timer. The `deadline` checkpoint and `OutOfTime` work as before. On the session pooler and the local database, nothing changes. `keep_on_wait=` forces either behavior.
2. **Pacing.**
   - Database pacing stays, because the Kestrel-1 worker may return and two machines would then fetch at once.
   - **The pad is measured.** A worker sleeps from the moment its reservation's reply arrives, so its request goes out late by the reply's trip back. That trip is shorter than the reservation's round trip. The gap after a reservation can only shrink by the lateness of that reservation's own reply, so each reservation's pad must cover its own return trip, and nothing more. The pad is now the longest round trip among this process's last 16 reservations, at least 0.02 seconds and at most the old 0.25. Before the first reply it is 0.25. Over the transaction pooler (10 to 80 ms a round trip), a host gets about 0.93 to 0.98 requests a second instead of 0.8.
   - **The idle pacing connection is kept on the transaction pooler.** The reaper does not start for it.
   - **One lock per host.** Each host has its own lock, held across that host's sleep. The shared lock only guards the dictionary of locks.
3. **robots.txt is kept on disk for at most 24 hours** (RFC 9309 section 2.4). The cache is a file per scheme and host under `KESTREL_RATE_DIR/robots/`. Only a 2xx or 4xx answer is kept. A 5xx answer or a failed fetch is never kept, so the request still fails closed and asks again later. The cache is used only when `KESTREL_RATE_DIR` is set: `run.sh` sets it, and a test or a one-off command without it cannot write the workers' copies.
4. **HTTP keep-alive** (`kestrel_ingest.keepalive.Pool`, standard library `http.client`).
   - Connections are kept per scheme, host, port and TLS context, for 30 seconds idle, or for the server's `Keep-Alive: timeout` less one second when that is shorter.
   - Sometimes a server has already closed a reused idle connection, and the request fails before any answer comes back. The request is then sent once more on a new connection. The server answered nothing on the old one, so the host still sees one request.
   - Network errors are raised as `URLError`, as from urllib. Redirects are followed as urllib follows them.
   - **gzip.** `PoliteClient` offers gzip on a request that is not conditional and whose caller did not ask for gzip, and decodes a gzipped answer. The stored body is therefore byte for byte the uncompressed answer, and SHA-256 and change detection do not move. A conditional request does not offer gzip: some servers give the gzipped answer its own ETag and never match it again, which would turn every 304 into a 200. A host whose gzip answer does not decode is asked again uncompressed from then on. `accept_gzip=True` still returns the compressed body (decision 0231).
   - **R2.** `R2RawStore` keeps its connection open. It also skips the HEAD and the PUT for a key it already stored or found in this process; the key is the body's SHA-256, so the object cannot differ. A key new to the process still costs a HEAD, and a PUT only when R2 does not have the object. A PUT without the HEAD would re-upload every unchanged list page as a billed write.
5. **Startup.**
   - **`run.sh` reads the commit from `.git` with shell builtins** (it follows a worktree's `gitdir` and `commondir`, and falls back to `packed-refs`) and exports `KESTREL_CODE_VERSION`. No start runs `git rev-parse`. The brief asked for the value to be set at deploy. That would go stale on the archbox, whose `kc-update` timer fast-forwards the checkout without running `deploy.sh`, so `deploy.sh` and `bootstrap.sh` are unchanged.
   - **The schema guard runs once per database, commit and migration count.** The guard is run with `--sentinel PATH`, where PATH (under `KESTREL_RATE_DIR/schema-guard/`) is named by the first 16 hex characters of the database URL's SHA-256, the commit, and the number of migration files. After a passing check, the guard writes PATH, which records the commit and the Alembic head, and removes that database's older records. While PATH exists, `run.sh` starts no guard process. A database that has reached a commit's head stays there, because migrations only go forward. A database behind the code still exits 75 and writes nothing. A commit that cannot be read, or a missing database URL, runs the guard as before.
   - **`start_run` writes `host` and `pid` in its insert.** `run_guard.track(..., owner=False)` then only registers the run.
   - **`run.sh` defaults `KESTREL_POOL_MODE` to `transaction`.** `maintenance.py` now asks for the session pooler, because `partman.run_maintenance_proc()` commits inside one CALL. `districts/blocks.py` keeps `needs_session = True`: its temporary tables span the importer's statements, and the census run happens once a decade, so moving it is not worth the risk. `test_k261_pool_mode.py` still passes. Every other module that keeps session state already connects with `session=True`.

## Measured, before and after

All counts come from `services/ingest/tests/test_k287_connection_reuse.py`, which runs against fixtures, a local HTTP server and the local database:

| Measure | Before | After |
| --- | --- | --- |
| Database connects, replayed Nebraska run (`Crawl-delay: 3`, 6 bills, at 1/30 time) | 6, one per bill (95 in production for 72 bills) | 1 |
| HTTP connections for robots.txt and 50 pages to one host | 51, one per request | 1 |
| Extra round trips per HTTP request (TCP, and TLS for HTTPS) | 2 to 3 for every request | 0 after the host's first request |
| robots.txt requests per host | 1 per process start | 1 per 24 hours per machine |
| Pacing pad per slot, transaction pooler | 0.25 s (0.8 requests a second) | 0.02 to 0.08 s (about 0.93 to 0.98 a second) |
| R2 per new raw object | HEAD and PUT, each on a new TLS connection | HEAD and PUT on one kept connection |
| R2 per object already stored in this process | HEAD on a new TLS connection | nothing |
| Transactions open across R2 calls in `store_raw` | none since K-286 | none (now tested) |
| `start_run` round trips | 6 | 2 |
| Process starts per job | 2 `uv run python` and 1 `git` | 1 `uv run python` (2 on a commit's first start against a database), no `git` |
| Database connects per job start for the guard | 1 | 0 after a commit's first start |

## Consequences

- On the transaction pooler, a run now keeps one client connection for its whole length. That costs no server connection while it waits, and it removes the handshakes.
- Tests that faked `urllib.request.urlopen` for `PoliteClient` now fake `kestrel_ingest.http._urlopen`, which has the same signature and answer. `test_k247_ny_text` expects the measured pad instead of the fixed one.
- `KESTREL_RATE_DIR` now also holds robots.txt copies and schema guard records. Clearing it only costs one robots.txt request per host and one guard run.
- Neon also proposed a long-lived scheduler daemon, a change to `kc-slot` lanes and a fix to the queue keys, and `backfill/runs.py` savepoints. All of these are outside the files this task owns and are left for other tasks.
