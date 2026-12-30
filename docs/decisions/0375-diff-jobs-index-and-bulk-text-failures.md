# 0375 Two text job statements read by key, and a failed bulk text state does not stop the rest

- Date: 2026-11-30
- Task: K-300. Changes decisions 0050 (diffs a reader asked for are kept) and 0319 (bulk text from directory listings).

## Context

On 2026-11-30 the production database was short of disk reads: nearly every active statement waited on `DataFileRead`, and Hawaii's bulk text run failed 10 of its 16 runs in a day, past the statement timeout. `pg_stat_statements` named the largest reader: the statement a text publish runs to drop the diffs of version pairs that are no longer neighbours. It keeps a pair a reader asked for by finding that pair's `diff_versions` job in any status. The two `dedupe_key` indexes on `ingest.jobs` are partial by status (open jobs, dead jobs), so no index served the check, and each publish read all of `ingest.jobs`: 11,444 calls at 7.7 s each, 344 million blocks read, more than any other statement. Production held about 78 `diff_versions` jobs. The second largest was `jobs.requeue_moved`, which puts back a claimed fetch job whose version's URL moved: it joined the version by `v.id::text = payload ->> 'version_id'`, and the cast kept the primary key out of use, so each call read all of `core.bill_versions` (3,989 calls at 5.1 s, 129 million blocks).

The Hawaii failures showed two faults in the bulk text job. A failed statement aborts the transaction, and the run was closed inside it, so closing failed too: the run guard closed it as "process exited before the run finished", without the reason. And the process ended there, so the states after Hawaii in the job's order (Michigan, Connecticut) did not run that hour.

## Decision

- A partial index `jobs_diff_versions` on `ingest.jobs (dedupe_key) where kind = 'diff_versions'` serves the check. Only a reader's request makes a `diff_versions` job, so the index stays small, and the check is one probe per pair. The statement keeps its meaning: a requested pair's diff is kept whatever its job's status (decision 0050).
- `requeue_moved` joins the version by `v.id = (payload ->> 'version_id')::uuid`, one primary key probe per job. A fetch_text job's payload always holds a version id.
- When a bulk text run raises, it rolls the transaction back, adds the error to the run's errors, and closes the run as failed. The job then goes on to the next state, and exits nonzero when any state failed.

## Consequence

- Every text publish stops scanning `ingest.jobs`, and a moved version's job stops scanning `core.bill_versions`, which frees disk reads for every other job on the Small compute.
- A failed bulk text run's row says why it failed, and one state's failure no longer costs the other states their run.
- The index build holds a share lock on `ingest.jobs` while it reads the table once, so the migration sets a 15-minute lock timeout, as decision 0063 does.
