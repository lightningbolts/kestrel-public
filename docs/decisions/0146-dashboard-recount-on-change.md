# 0146: Recount a dashboard only when its inputs changed

## Context

On 2026-11-26 the website was too slow to use: pages that read the database timed out, and
web queries waited on disk reads. The database (11 GB, with 256 MB of shared buffers) was short
of disk throughput. The hourly dashboard job (`kestrel_ml.dashboards`, decision 0016) recounted
every legislature and every district map each hour, whether or not anything it reads had
changed. Since the statistics were reset on 2026-11-20, the `kestrel_ml` role had read about
455 GB from disk, more than the normalizer. A 45-second sample during the K-03 backfill showed it
reading 131 MB against the normalizer's 73 MB. One run took about ten minutes and hit statement
timeouts, and the cron line had no lock, so a slow run could overlap the next.

Most of those recounts change nothing. Outside session, and for the states with no fast adapter,
a legislature's data changes a few times a day at most.

## Decision

The job records each scope's count in `ml.dashboard_refreshes`: the day it was counted for and
when the count began (the transaction start, before it read anything). A scope is recounted
only when one of these is true:

1. It was never counted, or it was counted for another day. Pace, makeup, and the last-7-days
   figures depend on the day.
2. A run for its jurisdiction finished at or after its count began, or is still running. A
   backfill commits as it goes, so its state is recounted each hour until the run ends. For a
   U.S. House map, the jurisdictions are the state on the map and the United States, whose bills
   its members sponsor.
3. A multi-jurisdiction run (`jurisdiction_id` null) finished since then, except the text
   worker's (`bill-text`, every five minutes). The text worker writes only summaries, diffs,
   line maps, comparisons, and related bills, which no dashboard or map reads. The others (people,
   Congress legislators, Census) run about daily.
4. For a legislature, the set of its sources that the latest health check finds past their
   freshness target differs from the set its summary lists as not current.

A scope with no new run has the same inputs only if every write to `core` that a dashboard reads
is logged as a run. The adapters log theirs. The daily restage pass
(`kestrel_ingest.pipeline.restage`, decision 0108) did not: it moves `last_action_on` and sets
died bills to dead with no fetch. It now logs a `replay` run (adapter `restage`) for each
jurisdiction where it changed a bill, after that jurisdiction's commit. It logs none for a pass
that changed nothing or for a dry run. A replay run is not a live run, so the health check
(which reads live runs) does not list `restage` as a source. The other writers that log no run of
their own (district outlines and populations, roles, seats, session kinds) run inside a logged
census, people, or Open States run.

A panel's sources' as-of times come from the runs behind its bills and members, so when no run
is new, they do not move either.

`python -m kestrel_ml.dashboards --all` recounts every scope. `--maps` still redraws every
outline, so it recounts every map. A map that fails is not recorded, so the next run tries it
again. The cron line takes a `flock`, as the other long jobs do, on top of the job's advisory
lock.

## Consequence

- A quiet hour recounts nothing beyond the few states with an hourly fast adapter.
- A run that writes nothing new still recounts its state. That is the same as before, and it
  needs no adapter to report its counts in one shape.
- A state whose run is stuck in `running` (a backfill that died without finishing its run
  row) is recounted every hour, as before, until the run row is closed.
- A new job that writes what a dashboard reads must log a run, or the dashboards miss its
  changes until the next day.
- A new adapter that runs often with `jurisdiction_id` null and writes nothing a dashboard reads
  should join `QUIET_ADAPTERS`, or it brings back the hourly full recount.
