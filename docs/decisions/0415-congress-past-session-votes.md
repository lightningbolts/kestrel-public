# 0415 Load a past Congress session's roll calls as a backfill

## Context

`core.votes` for Congress held only 2026 roll calls (House 329, Senate 279, Jan 5 to Nov 30,
2026). The live runner (`congress.live votes`, decision 0015) starts, with no cursor, at the
current session, and its cursor only moves forward. Its first run was in 2026, so the 119th
Congress's first session (2025: about 360 House and 650 Senate roll calls, H.R. 1's among them)
was never read (K-343).

## Decision

1. **A separate command, not a cursor edit.** `python -m kestrel_ingest.congress.live
   votes-backfill <congress> <session>` reads every House roll call of the session's year
   (`house_url(year, n)` from 1 until the next is not posted, past `MAX_ROLLS_PER_RUN` in
   batches) and every vote on the session's Senate menu. It goes through the live runner's own
   `_VoteRun.house_year` and `senate_session`, so raw storage (rule 3), the people match, bill
   linking and `write_loose_votes` are the live run's. It runs with kind `backfill`, adapter
   `us-votes`: no events and no deliveries (rule 5).
2. **The live cursor is left alone.** The command never calls `load_cursor` or `save_cursor`;
   the live runner's House year, Senate session, retry list and menu validators are unchanged,
   and the two can run at once (they read different sessions). `run_votes` is unchanged.
3. **Only a past session.** It refuses the current session (the live runner's), a future one,
   and a session other than 1 or 2, before it connects, and exits 2. A Congress before the
   119th is refused unless its `core.sessions` row is stored; from the 119th on, it upserts the
   row as the live run does (`_session_keeper`).
4. **No waiting for a bill.** The backfill keeps no retry list, so a vote whose bill is not
   stored is written on no bill at once (`_VoteRun.pending_days = 0`; the live run keeps
   `PENDING_DAYS`) and listed in the run's errors, which makes the run `partial`. For a past
   session the BILLSTATUS backfill has stored every bill, so these are bills Kestrel does not
   carry. A vote that fails to parse or fetch is listed in the errors; a rerun reads it again.
5. **A rerun is idempotent.** A stored vote is matched by its source key, so a second run
   stores the raw payloads again (rule 3) and writes no vote, cast or event.
6. **Polite as the live run.** The same clients: one request a second for the House Clerk, two
   seconds between Senate requests.
7. **Started by hand.** `infra/worker/job.sh congress-votes-backfill-start` (dispatchable from
   the worker-job workflow) runs it for `119 1`, detached, under its own lock
   (`/tmp/kestrel-votes-backfill.lock`, not the live runner's, so live polls go on), logging to
   `votes-backfill.log`. About 360 House reads at one a second and 650 Senate reads at two
   seconds: about half an hour.

## Consequence

The 2025 roll calls are loaded once the owner dispatches the job. They raise no alerts. Any
other past session can be loaded the same way from the command line. A vote stored on no bill
because its bill was missing stays there; it is reported, not retried.
