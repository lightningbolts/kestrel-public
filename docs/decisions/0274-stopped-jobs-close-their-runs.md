# 0274 Stopped jobs close their runs, and a dead host's runs can be closed

## Context

Decision 0110 has a TERM close a run as failed, with a second TERM ending the process at once, and has `stale_runs` close a run whose process is gone, but only on the run's own host.

On 2026-11-28 a `systemctl --user stop` of the archbox's Maryland job left run 3176 `running`. systemd sends TERM to every process of a unit, and `uv run` forwards the TERM it gets, so Python got two TERMs a moment apart. The second one ended the process before the first one's close could run.

Since 2026-11-26 the Kestrel-1 worker is disabled with its Azure subscription. Its runs 2557, 2664, 2665 and 2667 stay `running`, and `stale_runs` leaves them alone because no other host can check Kestrel-1's processes.

## Decision

1. The run guard ignores a second TERM that arrives within `DUPLICATE_TERM_SECONDS` (3 seconds) of the first, because it is the same stop delivered twice. A TERM after that still ends the process at once. A KILL still leaves the run to `stale_runs`.
2. `stale_runs --host-down NAME` (repeatable) treats every run owned by NAME, and older than `--hours`, as ended, in addition to this host's own runs whose process is gone (which `stale_runs` always closes). A person passes it only after checking that the host runs nothing. Naming the host the command runs on is an error.

## Consequence

A stopped job closes its run as failed with "process ended by SIGTERM". With Kestrel-1 disabled, its dead runs can be closed from the archbox with `--host-down Kestrel-1`. If Kestrel-1 comes back, stop its cron before running that command again.
