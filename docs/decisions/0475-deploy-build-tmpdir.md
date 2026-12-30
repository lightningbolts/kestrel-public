# 0475 Build the web deploy in the runner's temp folder

## Context

The deploy workflow's jobs run on `archbox-3` (decision 0104). The archbox's `/tmp` is a 16 GB
tmpfs mounted with `usrquota`, shared by the six CI runners, the headless build runs and their
pytest folders. On 2026-12-03 the deploy of `a055a399` failed in the web job:
`Failed to write to output file: write /tmp/open-next-tmp…/open-next.config.mjs: disk quota exceeded`.
At the time `/tmp/pytest-of-<user>` held 6.8 GB of folders under an hour old, which the hourly
cleanup does not yet remove. Three merged pull requests (492, 493, 494) waited on that deploy.

## Decision

The web job's build and deploy step sets `TMPDIR: ${{ runner.temp }}`, the runner's own temp
folder under its work directory on the home disk, which the runner empties after each job.
OpenNext and esbuild write their temporary files there.

The CI job's `make test` step sets `PYTEST_ADDOPTS: --basetemp=${{ runner.temp }}/pytest`, so pytest's folders go to
the same per-job folder. The pull request for this decision failed CI the same way first: 85 tests
failed with `OSError: [Errno 122] Disk quota exceeded`.

`TMPDIR` is not changed for the CI job or any step but the web build. `scripts/db/cluster-lock.sh`
keeps the lock that every runner and dev checkout shares under `${TMPDIR:-/tmp}`, so a per-job
`TMPDIR` there would give each job its own lock and break it.

The same quota left a stale cluster lock. A caller made `/tmp/kestrel-db-cluster.lock` at 01:56,
then died before its pid reached the folder's `pid` file. `cluster-lock.sh` cleared a lock only
when its pid named a dead process, so every later caller waited on the empty file, and the CI run
for this decision timed out after 60 minutes in `make db-up`. The script now also clears a lock
whose `pid` file is still empty a minute after the folder was made (a live owner writes its pid at
once), sets its exit trap before writing the pid, and exits if that write fails.

## Consequence

A full `/tmp` no longer blocks a production deploy, and CI's pytest no longer fills or fails on it.
A caller that dies before writing its pid now holds up the others for a minute, not forever.
Headless build runs and dev checkouts still write pytest folders to `/tmp`; the hourly
`kc-tmp-cleanup` remains the answer there.
