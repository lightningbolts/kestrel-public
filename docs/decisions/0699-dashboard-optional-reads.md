# 0699: The workspace dashboard's optional reads run in savepoints

## Context

On 2026-12-09 the owner opened their workspace dashboard and found no state map. The panel said "The map appears at 20 tracked bills" although the workspace tracked 31. On reload the map was back.

The map's read, `legislatures()`, runs a live-as-of lookup (`liveReads`, K-425) that finds each legislature and feed's newest succeeded live run. That lookup used `runs_adapter_started` and filtered about 1,100 runs per legislature and feed: 133,480 buffer reads and 214 ms on a warm cache. Under today's load it ran past the web role's 2 s statement timeout (Postgres logs 21:59 UTC). The page caught the error with `.catch(() => null)` and fell to the too-few note.

Six of the dashboard's reads were caught this way, all in one transaction. In Postgres one failed statement aborts the transaction, so every read after it failed too and quietly gave its fallback.

## Decision

- `liveReads` matches `runs_succeeded_jurisdiction`, the index made for this lookup (decision 0500), by writing `coalesce(r.jurisdiction_id, '') = j.id`. `j.id` is never null, so the rows are the same. In production the run lookup reads 440 buffers instead of 133,480.
- A new `optional()` in `lib/db` runs one read in a savepoint. On failure it rolls back to the savepoint, logs the read's name, and returns the fallback, so the reads after it still run. The dashboard's six optional reads use it.
- When the map's read fails, the panel says "The map failed to load. Use the table below for all counts." (the existing map failure wording), not that there are too few bills.

## Consequence

Each optional read costs two more short round trips (savepoint and release). A slow read now costs only its own panel, and the log names it.
