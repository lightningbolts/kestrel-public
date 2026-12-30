# 0310 Long runs give their database connection and slot back

- Date: 2026-11-28
- Task: K-232. Follows decisions 0079 (shared host pacing), 0105 and 0106 (backfill round trips), and 0281 (the text fleet and the 15 pooled connections).

## Context

The normalizer has 15 session-pooler connections on Small compute, and the owner will not raise that. On the archbox stand-in, `kc-slot` lets six jobs hold them, and it frees a slot only when the job's process exits. On 2026-11-28, first loads and long backfills held the four long slots for hours: California, Michigan, Massachusetts bills, Vermont votes, the Open States backfill, and the member scores. About 30 short adapters skipped every start with "no free database slot", and Illinois, Pennsylvania and Puerto Rico had never written a run.

The code showed four causes:

1. A fast adapter's first load is one process. It reads thousands of bills at one request a second (Vermont's Crawl-delay is 30 seconds), so it holds its slot from start to finish, often for hours.
2. Each run kept its database connection open while it waited on the network. A run spent most of its time on the polite wait between requests.
3. Each process with shared pacing (`KESTREL_SHARED_PACING=1`, the default in `run.sh`) also kept a second connection open, for `ingest.host_pacing`, for the life of the process.
4. Vermont's vote runner read the summary of every stored roll call still waiting for its journal again on every run, at 30 seconds a request, even when the journal was still not posted.

The live runs were not re-reading unchanged bills. Each live runner already sends conditional GETs or reads a change list (decision 0149), so cause 4 was the only re-fetch left.

## Decision

- **`kestrel_ingest.lease.LeasedConnection`** replaces the pg8000 connection in `fast.live.main`, the New Jersey bill runner, and the Vermont vote runner. It opens on first use. When a request has waited more than 2 seconds (`grace`) and no transaction is open, it closes the connection, and the next statement opens a new one. Its cursors move to the new connection, so adapter code is unchanged. `CountingClient` runs each request inside the lease's wait. A quick request keeps the connection, so a bill's fetch and its commit do not open a new one each time. The run's counts record `db_connects`.
- **A backfill run stops on time.** `run_cycle` gives a backfill run a deadline of `KESTREL_BACKFILL_SECONDS` (default 900; 0 means no limit). The run stops at the first commit after that deadline that saved a cursor (a write to `ingest.cursors`). That commit holds the run's progress. The run closes as usual, with `stopped_for_time` 1, and `OutOfTime` (a `BaseException`, carrying the run's result) leaves the process, so no code after the run marks the backfill done. A stop is the same as a clean exit right after that saved cursor. Every fast adapter already resumes from that point as a backfill: no events, no deliveries (rule 5). The next cron start, or the next `kc-slot` turn, goes on from the cursor. A run that saves no cursor until it ends never stops early.
- New Jersey's bill runner used to mark its backfill done after `run_cycle` returned. It now marks it in the last cursor the backfill saves, so a stop at that save still counts the backfill as done. It is the only adapter with code after `run_cycle`.
- **The pacing connection closes when idle.** `http._wait_db` records when it was last used. A daemon thread closes it after `PACING_IDLE_SECONDS` (5) without a reservation, and the next request opens it again. Requests to one host come about a second apart, so a process that is fetching keeps it.
- **Vermont stores the journal a pending roll call waits for** (`waits` in its cursor). While that journal is still not posted, a later run fetches only the journal, once per run however many roll calls wait on it, and does not fetch the summary. Every `RECHECK` (8) runs it reads the summary again, in case the journal link changed.

## Consequence

- A first load holds a `kc-slot` slot for about 15 minutes at a time, and the queue turns over between starts. A run that is fetching holds no pooler connection while it waits on the network, and releases its pacing connection once it has been idle for 5 seconds.
- Each release costs a new connection, about 3 round trips plus authentication, but only after a wait of 2 seconds or more.
- Adapters with their own `main` (the Congress, Open States and text runners, and the vote runners other than Vermont) are unchanged. They can adopt `LeasedConnection` the same way.
- Not done here, and left to the owner: leasing `kc-slot` slots from inside a process, or moving to the transaction pooler. Either one needs changes to pacing and to the `set_config` rule, and decision 0281 leaves both to the owner.
