# 0271 Local test runs clean up their scratch databases

- Date: 2026-11-27
- Task: none (owner request). Builds on decision 0089 and scripts/testing/scratch_db.py.

## Context

The Python tests copy the migrated database to a scratch one per test (`<base>_t1a2b3c4d`,
`_r`, `_h`, `_c`, `_dash`, `_dm` and so on) and hand it to `scratch_db.release()`. The root
conftest drops them all at once when pytest finishes. A run that is killed never finishes:
agent sessions time out long commands with SIGTERM or SIGKILL, and a closed terminal sends
SIGHUP. CI drops a dead run's databases by its `KESTREL_DB_NAME` prefix, but nothing did that
locally. On 2026-11-27, 3,062 scratch databases were created in one day, the local Postgres
volume grew to 136 GB, and the Mac's disk filled.

## Decision

1. **SIGTERM and SIGHUP end a pytest run the way Ctrl-C does** (root `conftest.py`), so a
   timed-out run still drops its databases at the end.
2. **`release()` also appends the name to a ledger**, one file per process, in
   `~/.cache/kestrel/scratch-dbs/<host name>-<pid>.txt` (`KESTREL_SCRATCH_LEDGER_DIR` overrides
   it). `drop_released()` deletes the file after its drops succeed. When a drop fails (the server
   restarting, say), it warns instead of raising, so pytest's summary still prints, and the
   ledger keeps the names for the next run.
3. **Each pytest run starts by dropping orphans**: the databases in every ledger on this host
   whose process has exited. This covers SIGKILL. Only names shaped like scratch copies are
   dropped, so a damaged ledger cannot name a dev database. These drops do not force: a database
   someone has opened since survives, and its name stays in the ledger for the next run.
4. **`make clean-test-dbs`** drops orphans and then every database named like a scratch copy
   (`scratch_db.SCRATCH_NAME`: a base, `_`, one of the known tags, then exactly as many hex digits
   as that tag's test uses, 8 or 6) that is not a template, is not the checkout's own
   `KESTREL_DB_NAME`, and has no connection. `--prefix` limits both steps. Those drops do not force, so a database a running test
   connects to meanwhile survives. `DRY_RUN=1` lists them instead. A test fails when a test file
   makes a scratch name with a tag the pattern does not know.

## Consequence

- A local `make test` leaves no scratch database behind, even when killed: what SIGKILL leaves is
  dropped when the next pytest run starts, except a database still held by a test at the moment of
  the kill, which `make clean-test-dbs` removes.
- Named dev databases (`kestrel`, `kestrel_k175`, `kestrel_k49_bench`) and templates are never
  touched. The web tests and the shell scripts in `make test` use fixed names they drop and
  recreate, so they do not pile up.
- Do not name a worktree database `<base>_<tag><8 hex digits>` (for example `kestrel_t` and a
  short commit hash): `make clean-test-dbs` would take it for a scratch copy. A 7-digit hash such
  as `kestrel_c4ee20bf` does not match. `DRY_RUN=1` shows the list first.
- `make clean-test-dbs` should run when no test run is in progress. A database that is not yet
  connected to in a run that is still going could otherwise be dropped from under it.
