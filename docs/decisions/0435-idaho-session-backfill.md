# 0435 An Idaho session read again as a silent backfill

- Date: 2026-12-01
- Task: K-365. Builds on decisions 0245 (the Idaho status list), 0352 (Idaho page digests) and
  0434 (floor sponsors, its "Reparse" section). Follows the Alabama `--backfill <session>`
  (K-347, decision 0418).

## Context

K-364 stores Idaho floor sponsors, but the 2026 measures stored before it have none. A live run
commits a measure only when its page digest moves, and decision 0434 item 7 keeps the digest
version, so a stored measure's floor sponsors would arrive only when its page changes, each as a
`sponsor.changed` event. The only silent way was a fresh backfill, which the runner starts only
with no cursor, and clearing the cursor by hand is an ad hoc production write that also makes the
next live run lose its list state. The owner approved a proper command on 2026-12-01.

## Decision

1. **The command.** `python -m kestrel_ingest.adapters.id_legislature.live --backfill <year>
   [--dry-run]`, the session named by its year as Idaho's `core.sessions` rows are ('2026'). It
   opens a backfill in the cursor (`backfill` with `reload` set to the year) holding every
   measure of that year in the cursor's list, and runs it through the first run's code path
   (`_Run.backfill`): one run of kind `backfill` (no events, no deliveries, rule 5), progress
   saved every `BACKFILL_CHUNK` measures, one request a second through the shared polite client
   (rule 12), each page stored with its `ingest.raw_objects` row before it is parsed (rule 3).
2. **Which pages it commits.** The opposite of a live run: a page whose digest is the one last
   committed is committed again, because the newer parser reads more from the same page; a page
   with no stored digest is committed too. A page whose digest moved since the live runner last
   committed it holds news (a new action, a vote), so the backfill leaves it alone (counted
   `pages_changed`, its read time and digest unchanged) and the live run records its events. The
   committer still writes nothing for a measure whose snapshot hash did not change (rule 4).
3. **What it leaves alone.** It does not read the status list. The cursor's lists, table digests,
   `checked_at`, retry and quiet queues stay as they were, so the next live run sees the same list
   state it would have seen, and finds each page the backfill read with the digest it last stored
   (no commit, no event). Each read measure's `fetched` time moves, so the rotation reads it last.
   A measure the list holds and the cursor does not yet know is the live run's, as new.
4. **Resuming.** The backfill's place is in the cursor, so a run stopped for time (decision 0310)
   or a crash goes on at the next start, cron's included, as a backfill until every measure is
   read. While it is open, live polling of Idaho waits. A measure that fails to fetch is named in
   the run's errors and not queued (the quiet queue's read would skip an unchanged page); run the
   command again to read the session again.
5. **Refusals.** No cursor (the first run backfills everything already), a year that is not a
   tracked session, or another backfill still open (the first run's, or another year's): the
   command prints why and exits 2 before any run starts. The same year's open backfill resumes.
6. **`--dry-run`** prints the measures the backfill would read (what is left of an open one),
   from the cursor. It makes no request, starts no run and writes nothing.
7. **The lock.** The command does not take a lock itself; the operator runs it under the live
   job's `flock`, so the two never run at once: `/tmp/kestrel-id-legislature.lock` on the worker
   server (`infra/cron/crontab`) and `/tmp/kc-id-legislature.lock` on the archbox stand-in
   (`kc-id-legislature.service`). Use `flock -n` on the host whose jobs run (decision 0388): it
   fails at once if a live run holds the lock; try again a minute later.

## Consequence

- The stored 2026 Idaho measures get their floor sponsors with no alert. Idaho is out of session
  until January 2027, so few pages have moved, and those few come through the live run with
  their events, floor sponsors included.
- A whole-session read costs one request a measure at one a second, in 900-second runs that the
  next start resumes. `--dry-run` gives the count first.
- The same command fills whatever a later parser change adds to unchanged pages, without bumping
  the digest version.
