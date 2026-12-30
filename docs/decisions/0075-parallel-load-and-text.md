# 0075: Load several states at once, and fetch text with several workers

## Context

On 2026-11-23 the K-03 load had taken five days to load six states, one at a time, and then
stopped: one bill's `select ... for update` hit the database's 120-second statement timeout in
California, and the error ended the whole command. The database spent little of that time
working; each bill is many round trips from the worker server, so one process mostly waits. The
text queue moved about 300 fetches an hour with one worker, mostly PDF parsing and database
work, not the 1 request per second per host limit. The owner asked for both to be made faster
and the load restarted.

## Decision

- **A bill is retried, then logged.** A bill whose transaction fails with a statement timeout
  (57014), a lock timeout (55P03), a deadlock (40P01), or a serialization failure (40001) is
  rolled back and tried again after 5, 10, 20, and 40 seconds. After that, or after any other
  error, the bill is logged in the run's errors (`bills_failed`), the run ends `partial`, and
  the state goes on. Nothing of the bill is written, so the next run over the dump writes it.
  A state stops when 25 bills in a row fail, or when its connection is gone.
- **`--jobs N` loads N states at once**, each in its own process with its own two connections.
  The largest states (bills in the dump) start first. A state that fails does not stop the
  others. A state that failed or skipped a bill runs once more at the end, which writes the bills
  it skipped; if any is still incomplete the command exits 1, so the K-03 job does not mark the
  month done and `k03-start` runs it again.
  `k03-backfill.sh` passes `--jobs ${K03_JOBS:-3}`: the worker has 2 vCPU and 8 GB shared with
  the staging Postgres, and core is on Supabase Micro.
- **Two more text workers.** Cron starts two `python -m kestrel_ingest.text.worker --fetch-only`
  workers beside the main one, each under its own lock. They run only `fetch_text` and
  `diff_versions` jobs. Jobs are claimed with `skip locked`, a per-bill advisory lock keeps two
  versions of one bill from publishing at once, and `PoliteClient`'s per-host file lock keeps 1
  request per second per host across all three (decision 0046, rule 12). The model jobs
  (summaries, detailed summaries, comparisons, related bills) stay with the main worker, so the
  daily limits are counted by one process. This replaces decision 0046's "one text worker at a
  time."

## Consequence

The load and the text queue should each move about three times as fast. Bills that fail after
the retries are listed in their run's errors; the second pass, or the next `k03-start`, writes
them. `k03-relink` does not: it picks states by unlinked casts and missing versions only.
