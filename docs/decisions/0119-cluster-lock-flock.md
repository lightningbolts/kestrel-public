# 0119 The cluster lock uses flock where the host has it

## Context

`scripts/db/cluster-lock.sh` (decision 0002) makes checkouts on one host take turns at work that touches cluster-wide roles. It locks with `mkdir` and removes a lock whose owner's process is gone. That check has a race. A waiter reads the pid of an owner that has just exited, a second caller takes the free lock, and the first waiter then removes the second caller's lock as stale. Two callers then run at once. On 2026-11-26 the archbox went from three to six CI runners, and CI for PR 143 failed in migration 0003's `alter role ... set search_path` with "tuple concurrently updated", although every caller took the lock.

## Decision

- Where `flock` exists (Linux, and so every archbox runner), the script first takes an exclusive `flock` on `$TMPDIR/kestrel-db-cluster.flock` (default `/tmp`) and holds it on file descriptor 9 until the calling script exits. The kernel releases it when the process ends, so it never goes stale.
- The `mkdir` lock still runs after it. A checkout of an older commit takes only the `mkdir` lock, and it stays excluded while branches catch up with main. With `flock` held, only one caller from a current checkout reaches the `mkdir` step at a time, so the race above needs an older checkout to happen.
- macOS has no `flock`, so it keeps the `mkdir` lock alone, as before.

## Consequence

- `services/ingest/tests/test_cluster_lock.py` starts six callers at once and checks that their turns never overlap.
- Once every open branch includes this change, the `mkdir` step could be removed on Linux. Nothing depends on removing it.
