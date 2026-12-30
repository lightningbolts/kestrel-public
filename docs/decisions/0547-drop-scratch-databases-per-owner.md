# 0547 A scratch database is dropped when the fixture or test that made it is done

- Date: 2026-12-04
- Task: none (owner request). Changes decisions 0271 and 0501 for local runs; CI is unchanged.

## Context

Every scratch copy a test makes went to `scratch_db.release()` and was dropped only when pytest
finished, so a run held every copy it ever made. With parallel runs (`pytest -n`, decision 0501)
that was 300 to 400 copies per worker, about 10 GB each. On 2026-12-04 several agent sessions ran
the suite at once on the Mac: the local Postgres reached 54 GB, the disk fell to 3 GB free, and
Postgres crashed into recovery.

Dropping at the end was deliberate: every `DROP DATABASE` waits for an immediate checkpoint, and
drops made together share one. On a loaded cluster a lone drop took 3 s and two together 0.35 s,
and the checkpoint grows during a run, up to about 24 s, because each new copy dirties about 25 MB.

`release()` is called right after a copy is made (or in the fixture's own teardown), never when the
fixture is done with it, and 90 call sites use it, many in module-scoped fixtures.

## Decision

1. **The root conftest tracks the owner of each release**: the fixture whose setup is running
   (`pytest_fixture_setup`), else the test whose body or teardown is running
   (`pytest_runtest_call`, `pytest_runtest_teardown`). A module or session fixture is torn down
   during the teardown of the last test that uses it, so what it releases in its teardown belongs
   to that test.
2. **When the owner is done** (`pytest_fixture_post_finalizer`, or the end of the test's teardown),
   `scratch_db.finish()` queues its copies for a background thread. That thread drops whatever has
   queued all at once, six at a time per process, so tests never wait for a checkpoint and drops
   that queue up together share one. Six per worker keeps eight workers and their tests under
   `max_connections` (100).
3. **The end of the run** still drops whatever is left: copies released with no owner, and drops
   that failed. The ledger (decision 0271) is unchanged, so a killed run's copies are still dropped
   by the next run or `make clean-test-dbs`.
4. **`KESTREL_SCRATCH_DROP=end`** keeps the old behavior: every drop at the end. CI sets it, because
   six CI jobs and the lab harness share the archbox cluster (decision 0089) and its step drops a
   run's databases by prefix.

None of the 90 call sites changes.

## Consequence

A serial run holds only the copies its live fixtures use: five ingest test files peaked at 1 copy
instead of 20, and ran in 26 s instead of 47 s. Under `-n 2`, 20 ingest files peaked at 48 copies
instead of 86. Drops trail the tests by about one checkpoint, so the number held stays roughly
flat instead of growing with every test, and a full parallel run no longer holds a copy for every
test it ran.

Checkpoint time limits how far behind the drops fall. Turning off `fsync` in the local container
would make checkpoints nearly free, but it risks the named dev databases on a crash, and the archbox
uses the same compose file, so that is left for its own decision.
