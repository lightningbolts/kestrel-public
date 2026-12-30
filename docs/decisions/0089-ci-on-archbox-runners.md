# 0089 CI, deploy, and worker jobs run on the archbox runners

## Context

The repository is private, so GitHub-hosted runners draw on the account's 2,000 free Actions
minutes a month. CI used them up in November 2026, and with a $0 spending limit every workflow
stopped: CI, deploy, and the worker jobs. Kestrel does not pay for compute it can run itself.

## Decision

Every job runs on `[self-hosted, archbox]` (decision 0104 adds a third runner for main): two repository runners on the archbox
(`~/actions-runner/archbox-1` and `archbox-2`), each a user systemd service
(`gh-runner@.service`, lingering, restart always) running as the archbox user.
  The service starts `run.sh` through `newgrp docker`
  (`ExecStart=/bin/sh -c "echo exec %h/actions-runner/archbox-%i/run.sh | /usr/bin/newgrp docker"`):
  the lingering user manager keeps the groups it started with, and Arch has no `sg`.

- The runners persist between jobs, so a job never writes to the home directory. The deploy key
  and known hosts go in `$RUNNER_TEMP`, and a final `if: always()` step removes them.
- CI shares the archbox's one dev Postgres container. Each run sets
  `KESTREL_DB_NAME=ci_<run id>_<attempt>`, so its database and its scratch databases (schema
  test, drift, restore) carry that prefix and never touch the dev database or another run. The
  cluster lock already serializes role changes. A final step drops the run's databases.
- Two runners let CI and a deploy or worker job run at once. The archbox CPU is shared with the
  K-03 load and the text workers, so CI can be slower while those run.

## Risks accepted

- **The worker credentials.** A CI job runs as the archbox user, with Docker, so the code on a
  pull request branch can read `~/.config/kestrel/worker.env` (decision 0079) without the
  `production` environment's protection. Only the owner can push to this private repository, and
  CI skips any pull request from a fork, so the code that runs is the owner's own or an agent's
  the owner started, which already runs on the archbox with that file. A runner account of its
  own, without Docker access to the host, would close this. It needs root on the archbox.
- **The dev database container.** CI and the archbox dev checkouts share the `kestrel` Compose
  project. A pull request that changes `infra/postgres` rebuilds that container from its image
  and leaves it running. The volume stays, and the next `make db-up` from main rebuilds it.

## Consequence

Workflows no longer depend on hosted minutes. When the archbox is off, jobs queue until it is
back. Production secrets still reach only jobs in the `production` environment, which run only
from `main`; pull requests come from this repository only, so no outside code runs on the box.

## Note, 2026-11-26: a 60-minute job limit

With six runners on the archbox (archbox-1 to 6), up to six CI runs share the one Postgres container. On 2026-11-26 every run from about 01:00 UTC was cut off by the 30-minute limit during `make test`, with no test failing. One run had reached 69% of the tests by then. Alone, a run takes about 20 minutes. The `ci` job's limit is now 60 minutes, so a run slowed by load finishes instead of starting over. A run that hangs still stops at 60 minutes.
