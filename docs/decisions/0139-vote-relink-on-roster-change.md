# 0139 Vote adapters relink casts only when the roster changes

Date: 2026-11-26

## Context

The Arkansas, Massachusetts, Minnesota, New Jersey and Vermont vote adapters end every live run with a relink (decision 0053): one query reads every stored cast of the source that has no person, and the roster links the ones it can now name. On 2026-11-26 the health page showed four of the five as Failing, with 4 to 9 failed runs each in 24 hours.

Every failure was the relink's read hitting the 2-minute `statement_timeout` of `kestrel_normalizer`. The query plan is cheap (a scan of `core.votes` and an index lookup of null-person casts), but the production database reads at about 1.7 MB a second while the job queue sort (fixed in PR 186) and the K-03 load compete for disk. The Minnesota read took 145 seconds for 13,000 pages. The failure handler then called `finish_run` in the aborted transaction, which raised again, so the run stayed `running` until the run guard closed it.

## Decision

- The relink runs only when the roster differs from the one the last finished relink used. The roster's SHA-256 fingerprint is kept in a cursor row of its own, `<adapter>:relink` (`kestrel_ingest/pipeline/relink.py`). The roster is the only input that can change the relink's answer: a cast the roster could not name when it was stored cannot be named by the same roster later. The people and legislators imports change rosters about once a day, so the relink runs about once a day instead of every run.
- A run that skips the relink counts `relink_skipped`; one that runs it counts `casts_relinked`, as before.
- The relink transaction gets `statement_timeout = 10min`.
- A failed relink is an error on the run (status `partial`), not a failed run. The votes the run read are already committed. The fingerprint is not saved, so the next run tries again.
- Each failure handler rolls back before `finish_run`, so a failed run is recorded as failed.

## Consequence

- In the steady state a vote run reads no unlinked casts at all.
- A slow database can still make the relink fail, but the health page then shows Partial with a `relink` error, and the run's new votes are kept.
- Massachusetts' relink also depends on the current session number and the Speaker's member code (read from the House leadership page during the run), so both are part of its fingerprint.
- This does not fix the disk pressure itself. PR 186 (job claim) and the end of the K-03 load do.
