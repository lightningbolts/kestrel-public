# 0973 The daily sweep also drops test databases, and test Chrome fetches no components

- Date: 2026-12-27
- Task: K-1199. Extends decisions 0271 and 0488.

## Context

The Mac's free space fell from 102 GB to 43 GB in eight days. Two of the leftovers were:

- 42 scratch databases, about 10 GB, from runs that ended without dropping them. `make clean-test-dbs`
  finds these, but someone has to run it. The next pytest run drops only what a ledger names, and no
  ledger was left.
- 11 partial downloads of one Chrome component in the temporary folder, about 25 GB. Each stopped
  within two minutes, as when a short headless run ends.

A headless Chrome started with the test launcher's flags put about 90 MB of components in its empty
profile within 100 seconds (149 MB, against 60 MB with `--disable-component-update`). That trial did
not reproduce the large download, so the launcher is a likely source of it, not a proven one.

## Decision

1. The launchd job that `make install-worktree-sweep` installs runs `scripts/dev/daily-sweep.sh`:
   `prune_worktrees`, then `clean_test_dbs`. Each runs even when the other fails, because local
   Postgres is often stopped at 04:30.
2. The browser test launcher passes `--disable-component-update`.

## Consequence

Leftover test databases last a day at most on a Mac with the job installed. `clean_test_dbs` still
never drops a named database, one in use, or one in a live run's ledger. A Mac that installed the job
before this must run `make install-worktree-sweep` again. A headless Chrome started by hand, without
the launcher, can still leave downloads behind.
