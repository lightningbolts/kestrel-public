# 0922 A change is tested once, and its two test suites run side by side

- Date: 2026-12-24
- Task: K-1056 (owner request). Builds on decisions 0007 and 0117 (deploys follow main's ci), 0501
  (parallel pytest) and 0547 (scratch databases).

## Context

A change reached production about 40 minutes after its last push: 19 minutes of ci on the pull
request, the same 19 on main after the merge, then the deploy. Pull requests are merged one at a
time, each up to date with main, so main's run tested the very files the pull request's run had just
passed. It could only find a test that fails by chance, and on 24 December one did, which held a
release back for an hour.

Of the 19 minutes, the Python tests took 8.5 and the web tests 9, one after the other.

## Decision

1. **The same code is tested once.** When a pull request's ci passes, it stores an artifact named
   `tested-tree-<tree>`. The tree is git's hash of every file's path, mode and contents in the merge
   ci checked out. A push to main looks for its own tree (`scripts/checks/tested_tree.py`) and skips
   the tests only when a completed, successful `ci` run of a pull request from this repository
   recorded that tree within a day. The `ci` job then still passes, so the deploy starts as before.
2. **Anything else runs everything:** one byte of difference, a branch that was behind main, a direct
   push, a record over a day old, or a lookup that fails. "Re-run jobs" on a main run also runs
   everything.
3. **`make -j2 test` in ci.** `make test` is now `test-python` then `test-web`; ci runs the two side
   by side. The web tests get their own copy of the migrated database, `<name>_web`, because each
   pytest worker copies the first one, which Postgres refuses while anyone is connected. `-k` lets
   one side finish when the other fails. Nothing was removed from either, and `make test` by hand
   still runs both in order. Vitest gets 12 workers there instead of its default 23: with both
   suites running, the default asked for more cores than the host has, and two of the
   first runs failed on a test that ran out of time (K-1051).

We did not split the tests over several jobs. All runners share one host and one Postgres, so more
jobs would repeat the setup and compete for the same cores.

## Consequence

- Every test still runs on the exact code that goes live.
- Main no longer catches a test that fails by chance. The pull request's own run still does.
- Measurements are in `docs/tasks/K-1056.md`.
- If the host is short of memory or connections with both suites running, drop `-j2` in `ci.yml`.
