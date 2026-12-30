# 0715 Hourly stale-run reaper

## Context
On 2026-12-10 about 67 `ingest.runs` rows sat at `running` for 1 to 2 days (statute fetches stopped by hand, bill-text runs cut off by the 2026-12-09 outage) on Kestrel-1 and the archbox. `stale_runs` (decision 0110) already closes a run whose process is gone, but a person had to run it, so nothing ran it.

## Decision
The worker crontab runs `stale_runs --hours 4 --apply` every hour at 37 past. It marks a run `failed` with a note only when the run belongs to this host and its process is gone or was reused; a run whose process lives is never touched. The archbox runs the same command from a user timer, `kc-stale-runs`. It deletes no row.

## Consequence
Open runs no longer pile up after a kill or reboot. A legitimate job that runs over 4 hours is safe because its process is alive.
