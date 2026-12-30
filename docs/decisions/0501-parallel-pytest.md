# 0501 The Python tests run in parallel, each worker in its own copy of the database

- Date: 2026-12-03
- Task: K-442
- Builds on: decisions 0089 (the archbox runners share one Postgres), 0117 (CI on main), 0271
  (scratch database cleanup), 0364 (the production connection in tests), 0475 (pytest's folders
  in CI)

## Context

CI run 47223569813 took 27 minutes; `uv run pytest` was about 24 of them, 5,083 tests on one
core of a 24-core host. Every task pays that twice (its pull request, then main before the
deploy). The tests already copy the migrated database to a scratch one per test and drop the
copies at the end (decision 0271), but they were never run in more than one process.

## Decision

1. **`make test` runs `pytest -n $(PYTEST_WORKERS) --dist worksteal`** with `pytest-xdist`
   3.8.0 (MIT, with `execnet`, MIT; about 330 KB together; no network call), a dev dependency.
   `PYTEST_WORKERS` defaults to one per core, at most 8; CI sets it to 6. `PYTEST_WORKERS=0`, or
   `uv run pytest` / `uv run pytest -p no:xdist`, runs the suite in one process as before.
2. **Each worker copies the base database to its own** (`<base>_xw<8 hex>`, named from the run
   and the worker id) at the start of its session, and points `KESTREL_DB_NAME` at it before
   any test module is imported (root `conftest.py`, `pytest_configure`). `create database ...
   template X` fails while anyone is connected to X, and many tests connect to the base itself
   (`test_maintenance.py`, `test_k287_connection_reuse.py`, `test_k93_rosters.py` and others) or
   derive fixed names from it (`<base>_k352_test`, `<base>_os_backfill_test`). With a base per
   worker, only that worker uses it, one test at a time, so no test needed a lock or a serial
   mark, and the fixed names stay distinct per worker. The worker copies retry for 120 s while
   someone else holds the base (SQLSTATE 55006). The worker is told apart by
   `config.workerinput`, not by `PYTEST_XDIST_WORKER`, which a pytest run that a test starts in
   a subprocess inherits.
3. **Cleanup under xdist** (`scripts/testing/scratch_db.py`). Each worker is its own process,
   so it has its own ledger. The worker base is written to the ledger before the copy, and at the
   end `drop_worker_bases()` drops every database named after it, then the base, then deletes
   the ledger. Only the controller runs `drop_orphans()` at the start, and a ledger is read only
   once its process has exited, so a worker never drops a live sibling's databases. A dead
   worker's ledger drops its base and everything named after it. A process never drops the
   database it runs in or one it was copied from (`_in_use`). `make clean-test-dbs` also drops
   what is named after a leftover worker base, and skips names in a live process's ledger.
   Drops at the end use 3 connections per worker instead of 16 and retry twice: eight workers
   ending at once at 16 each passed `max_connections` (100), and about 100 drops per worker
   failed in the first trial.
4. **Two test fixes the parallel runs exposed.** No assertion changed.
   - `test_k93_runs.py` commits `k93-test` runs by design, and those rows went to the base. In
     one process, the tests that count runs ran earlier in file order. In parallel they ran after,
     in a copy of a polluted worker base. The file now works in its own scratch copy, which its
     child processes use too.
   - `test_k312_narrow_reads.py` built a dict from several job rows per version with no `order
     by`, so which row won depended on the plan; it reads them `order by id` now.
5. **Two Open States backfill tests no longer sleep 300 s.** They patched `backfill.time.sleep`,
   but `with_retries` took `time.sleep` as its default argument when it was defined, so each
   failing pass really waited out the 5+10+20+40 s backoff (75 s; 150 s for the two-pass case).
   They now patch the default too. Being in one file, they ran back to back on one worker and set
   a 5-minute floor on the parallel run.

## Measurements (archbox, 24 cores, shared Postgres 17, `max_connections` 100, `/dev/shm` 1 GB)

| Run | pytest wall time | Result |
| --- | --- | --- |
| Serial, main bd652a75 | 22 min 24 s | 5,124 passed, 1 skipped |
| `-n 8`, before the backoff fix | 6 min 16 s | 5,126 passed, 1 skipped |
| `-n 12`, before the backoff fix | 5 min 45 s | same |
| `-n 16`, before the backoff fix | 5 min 6 s | same |
| `-n 4` | 5 min 26 s | same |
| `-n 8` | 3 min 22 s | same |
| `-n 12` | 3 min 53 s (load average 34 from other sessions) | same |
| `-n 16` | 2 min 47 s | same |
| `make test`, default 8 workers | pytest 3 min 10 s to 6 min 13 s; whole target 4 to 9 min | see below |

The two extra tests are this task's own (`test_scratch_db.py`). Connections, sampled every 2 s:
about 2 per worker at peak (16 for 8 workers, 23 for 16), and `/dev/shm` use did not change.

**Worker count.** Past 8 the gain is small and uneven, because the box is shared and the long
tests (`test_k175_coverage.py` setup 28 s, `test_wa_pipeline.py` 27 s) set the floor. CI runs up
to six jobs at once on one host and one Postgres: 6 workers hold about 12 connections, so six
jobs in pytest at once stay near 72 of the 100, leaving room for the dev checkouts, and 36
workers do not oversubscribe 24 cores much, since the tests mostly wait on Postgres. Locally,
`make test` takes min(cores, 8).

**Serial marks.** None. Every test passed in parallel once each worker had its own base.

**`make test` three times in a row.** The web suite (`pnpm -r test`, after pytest) leaves
orphaned `index_text` jobs in `$KESTREL_DB_NAME`, so the next local run's backfill-silence tests
fail (`50 == 0`). This happens in one process too, and CI is not affected because each CI run
has a fresh database. The local runs cleared those rows between runs.

**Postgres restarts on the shared cluster.** On 2026-12-04, during three of nine local `make
test` runs on `kestrel-db-1`, a backend exited with code 2 (01:29, 01:51, 01:52 and 01:54 UTC),
and Postgres restarted all connections and recovered. The tests running then failed with
`57P03`, and so did one CI job that was starting. The log has nothing from the backend that
exited, `/dev/shm` stayed under 1% and the disk was 25% full. CI jobs and about eight other
sessions were using the cluster at the same time, and the container had run six days without
such a restart before. On a private copy of the cluster (same image, `fsync`,
`full_page_writes` and `synchronous_commit` off as on `kestrel-db-1`, 127.0.0.2), seven
parallel runs and two runs at once passed with no restart:

| Private cluster run | pytest wall time | Result |
| --- | --- | --- |
| `-n 8`, fsync on (4 runs) | 12 to 14 min | 5,126 passed in the 4th run; in the first three, `test_a_terminated_run_still_drops_its_databases` timed out (30 s) because the drop waits on the slow checkpoints |
| `-n 8`, fsync off (3 runs) | 2 min 57 s to 3 min 2 s | 5,126 passed, 1 skipped |
| two `-n 6` runs at once | 7 min 8 s each | 5,126 passed, 1 skipped each; no 53300, 53100, 55006 or 57P03 |
| serial, `-p no:xdist`, fsync off | 17 min 56 s | 5,126 passed, 1 skipped |

If the restarts come back in CI, lower `PYTEST_WORKERS` in `ci.yml` first.

## Consequence

- CI's pytest step falls from about 24 minutes to about 4.
- A test that writes to `KESTREL_DB_NAME` itself and commits now pollutes only its worker's
  copy, but later tests on that worker see it, so tests must still roll back or use a scratch copy.
- Do not name a database `<base>_xw<8 hex digits>`: it is taken for a worker base.
- A new module-level database name derived from `KESTREL_DB_NAME` needs nothing extra: it is
  per worker and dropped with the worker base.
