# 0422 The archbox relink can be limited to named states

- Date: 2026-12-01
- Task: K-351. Extends decisions 0086 and 0111.

## Context

Decision 0111 refills the sponsors of the states loaded before the reader read them through
`k03-backfill.sh --relink`. That step never ran on the archbox, which ran the K-03 load
(decision 0086): its log has no relink. Production still holds Arizona's 57th Legislature,
2nd Regular Session with 2,190 bills and no sponsor rows, and Alabama's 2025 Regular Session
with 1,427 bills and none. `infra/archbox/k03.sh` had no relink command, and `k03-backfill.sh`
refused `K03_STATES` with `--relink`, so the only way to refill those two states was to re-read
every state the four relink flags pick.

## Decision

- `infra/archbox/k03.sh relink [STATE...]` runs `k03-backfill.sh --relink` detached, the same
  way as `start`: the same checks (clean main, the worker env file), the same pid, status and
  log, so `status` and `stop` work on it unchanged.
- With states named, they go to the job as `K03_STATES`, and the relink passes `--state` for
  each to `kestrel_ingest.openstates.backfill`. The backfill still runs only those of the named
  states that `--unlinked`, `--missing-versions`, `--missing-sponsors` or `--misfiled-votes`
  picks, so naming a state that is already complete writes nothing. With no state named, the
  relink re-reads every state the flags pick, as before.
- `K03_STATES` with `--loaded-elsewhere` is still refused: the handback is for every state.
- The relink still waits for `k03-done` in the state folder and still writes no events and no
  deliveries (rule 5).

## Consequence

The owner refills Arizona and Alabama on the archbox with `infra/archbox/k03.sh relink az al`
from a clean checkout of main, and follows it with `infra/archbox/k03.sh status`. The relink
reads the restored month already in staging; it runs no restore.
