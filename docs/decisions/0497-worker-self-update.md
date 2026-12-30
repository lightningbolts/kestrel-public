# 0497 The worker server keeps itself on the newest deployable main

- Date: 2026-12-03
- Task: K-439
- Builds on: decisions 0007 (CI/CD and the worker deploy), 0089 (the persistent runner), 0104
  (the archbox runner), 0117 (deploy forward commits), 0328 (the schema guard), 0365 (run.sh
  reads HEAD without git) and 0388 (one host runs jobs, `worker.disabled`, slot.sh)

## Context

The worker server (Kestrel-1, `/srv/kestrel`) changed code only when the deploy workflow's
`worker` job reached it over SSH after a merge. Kestrel-1 was down from 2026-11-26 to 2026-12-03.
Every worker job in that week failed and nothing retried, so it booted on 1a96124, a week old and
without the `worker.disabled` guard, and started its old crontab at once, doubling the archbox's
jobs. A worker job that fails for any reason leaves the host stale until the next merge that
touches worker paths, which can be days, and nothing reported that the host was behind. The
owner asked on 2026-12-03 for "a system in place for kestrel to update its repo consistently".

The archbox stand-in already did this with `kc-update` and `kc_target.py`, kept only on the
archbox.

## Decision

1. **`infra/worker/update.sh` runs every 10 minutes and at boot** from the crontab. It fetches
   `origin/main`, asks `kestrel_ingest.deploy_target` for the newest first-parent commit after
   HEAD whose migrations production has applied (the `kc_target.py` logic: it stops at the first
   commit `schema_guard.behind` would refuse), and when that differs from HEAD checks it out
   detached and runs that commit's own `infra/worker/deploy.sh`, as the workflow does. Only a
   commit that changes the versions directory is read again.
2. **It never loses work or moves past the schema.** It never migrates, never runs `git reset`,
   `git clean` or a branch switch. A tracked file with local edits stops it with the file list in
   the log. When `deploy.sh` fails it checks the old commit out again and reruns the old
   `deploy.sh`, so the venv and crontab match the code. A failed fetch or target check stays put.
3. **One lock, `/tmp/kestrel-deploy.lock`.** `update.sh` takes it (`flock -n` on the timer; at
   boot it waits up to 14 minutes), the workflow's worker job takes it around its checkout and
   deploy, and `deploy.sh` takes it when started by hand. Holders set `KESTREL_DEPLOY_LOCKED`, so
   `deploy.sh` inside them does not wait on itself. The lock lives in `update.sh`, not on the cron
   line, so a second run exits on it before it touches anything.
4. **No stale code after boot.** The `@reboot` line creates `/var/lib/kestrel/boot-pending` and
   runs `update.sh --boot`, which removes it when it finishes, whatever the outcome. While the
   marker exists and is under 15 minutes old (`KESTREL_BOOT_WAIT`), `run.sh` skips every job with
   a log line, right after the `worker.disabled` check. A host with `worker.disabled` still
   updates its code and still runs no jobs.
5. **The lag is reported in `ingest.runs`.** Each update run writes one row, adapter
   `worker-deploy`: `code_version` is the commit the host runs, `host` the host, `status` whether
   the check succeeded, and `counts.behind_since` the commit time of the oldest deployable commit
   the host has not reached (null when current). No migration: these are existing columns. The
   generic adapter rule skips these rows. The health check reads the newest one and records an
   incident at once (the row turns stale only after an hour, so no second check is needed) when
   the host has been behind for over an hour or has recorded no check for an hour. The incident
   closes when a later record is current. `python -m kestrel_ingest.deploy_target status` prints
   the worker's deployed commit next to main's tip for a status script; the `kestrel-status`
   script itself is not in the repo.
6. **CI stays the primary path.** The worker job keeps its SSH deploy, now with a 30-second
   connect timeout and one retry after 2 minutes when ssh exits 255, under the same lock (up to
   10 minutes), and a job timeout of 30 minutes. When the timer has already moved the host past
   the commit CI is deploying, the job leaves it there instead of moving it back.

## Consequence

- A host that misses a CI deploy catches up within 10 minutes, and within one update of booting,
  before any job runs on old code.
- Like `kc-update`, the timer can run a commit of main before its CI run is green, as long as its
  migrations are applied; a merged commit has passed its pull request's checks. Migrations still
  reach the host only through CI, so the schema guard keeps code behind the database.
- A host that is down, or whose update keeps failing, opens a `worker-deploy` incident within an
  hour. A host that is retired for good keeps that incident open until its records are deleted.
- `/health` lists a `worker-deploy` row next to the adapters.
- `ingest.runs` gains 144 small rows a day.
- Tests: `services/ingest/tests/test_k439_self_update.py` (a temp origin and host, the stub
  `deploy.sh`, the lock, the boot marker, run.sh's wait) and `test_k439_deploy_health.py`.
