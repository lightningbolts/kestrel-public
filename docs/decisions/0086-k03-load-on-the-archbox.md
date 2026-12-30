# 0086: The K-03 bill load on the archbox, handed back to the worker server

## Context

The K-03 load runs on the 2-vCPU worker server, three states at a time (decision 0075). The run
started on 2026-11-23 finished only California in about 20 hours, with about 45 states left.
The worker also runs the staging database, the scrapers, and the text workers. The scrapers for
every state but Oregon, the vote cast relink, and the version refill all wait on `k03-done`.

The owner approved the archbox (24 cores) as a production worker for the text fetch and, if
useful, the bill load (decision 0079). The K-03 job could not move: it had no way to stop a
run, to skip states already loaded, or to mark the load done on the worker server when another
machine did the loading.

## Decision

- `backfill --skip-done` leaves out every state with a `succeeded` backfill run whose raw
  object has the manifest's SHA-256. A run that ended `partial` or `failed` does not count, so
  that state loads again. `k03-backfill.sh` passes it on every load except `--force`, so a run
  that stops part way picks up where it stopped, on either machine.
- `K03_STATES` (lower-case two-letter codes) loads only those states, then stops with no
  report, no month marker, and no `k03-done`.
- The worker job `k03-stop` sends TERM to the K-03 job's process group (the job and its
  loader processes), waits up to 60 seconds, and writes `stopped` to the status file. Staging
  keeps its restored data.
- `infra/archbox/k03.sh start [STATE...] | status | stop | staging-stop` runs
  `k03-backfill.sh` on the archbox from a clean checkout of `main`, with its files under the
  home directory, 8 states at a time by default, and the shared request pacing of decision
  0079. Staging stays up between runs until `staging-stop`.
- The worker job `k03-finish` runs `k03-backfill.sh --loaded-elsewhere` on the worker server:
  it needs the month's manifest there, skips the restore and the backfill, and writes the size
  report and `k03-done`, which start the all-state scraper runs.
- The relink stays on the worker server (`k03-relink`), since it checks `k03-done` there and
  reads few states.

The order of work: a test run of one small state on the archbox while the worker server keeps
loading; then `k03-stop`, `k03.sh start` for the rest, `k03-finish`, `k03-relink`, and
`k03.sh staging-stop`.

## Consequence

The load can use the archbox's cores, and a stop on either machine loses at most the states it
was loading. Two loads must never run at once: they would write the same bills. Stop the
worker server's load before the archbox loads a state the worker may reach. A state stopped by
TERM leaves its `ingest.runs` row `running`, since the loader process ends before it can write
its status; the next load writes a new run for that state.
