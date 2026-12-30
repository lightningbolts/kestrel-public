# 0357 South Dakota live runs read only what changed

- Date: 2026-11-29
- Task: K-279
- Builds on: decisions 0185 (the South Dakota fast adapter), 0149 and 0150 (fast adapters),
  0341 (Colorado: vote pages read back, capped retries, a sweep), 0343 (Kansas: skipping
  unchanged bills before the committer)

## Context

The task brief reported production numbers for `sd-legislature` on 2026-11-29: about 7 runs a
day, each about 1033 seconds, 393 requests and 86 bills counted as changed, almost all of them
with `stopped_for_time`. The brief read these as live runs. They were the one-time backfill:

- `fast.run_cycle` sets `stopped_for_time` only on a backfill run, at the
  `KESTREL_BACKFILL_SECONDS` cap (900 seconds). A live run has no such stop. Its own 150-second
  budget leaves bills for the next run and counts them as `bills_left`.
- The 2026 session has 666 bills. At 86 a run, the backfill takes 7 to 8 runs, which matches the
  7 runs a day. `changed` 86 is the committer's count: each bill was new to this source.
- A backfill bill costs its detail, its versions and each roll call, about 4.6 requests at the
  shared pacer's 1.25-second slot, plus about 40 statements at 56 ms each. That is about 8
  seconds a bill, close to the 1033 / 86 = 12 seconds seen in production with response time
  added. At those rates the requests take most of the time, about three quarters.

We checked the K-142 runner for an unstable hash on the recorded fixtures. Parsing the same
payloads twice gives the same `content_hash`: a second run over all eight bills writes nothing
(`test_the_same_payloads_twice_write_no_events`, and the new
`test_a_second_run_over_the_same_payloads_writes_nothing`). An unchanged poll costs one request
and stores nothing. The runner was already incremental. We timed it locally against the
fixtures (replayed HTTP, local database). The commit step took 85 to 90 percent of a run's time:
0.142 of 0.170 seconds for the 8-bill backfill, and 0.237 of 0.274 seconds for the 5 changed
bills of the before and after pair. Fetch and parse took about 5 ms each, and parsing the whole
666-bill BillStatus took about 50 ms.

The K-142 runner still had five weak points in session:

1. Every read of a changed bill fetched every roll call it names, though a posted roll call does
   not change. Late in a session a bill names 10 or more.
2. A bill that failed kept its old digest, so every run counted it as changed and read it again,
   with no cap.
3. The versions recheck ran once a day for every bill changed in the last 3 days, in one run.
   On a busy day that is a few hundred requests in one run. Once the run passed its budget, the
   bills not yet rechecked were skipped for the day.
4. Nothing caught a sponsor added with no action. Nothing caught a version posted after the
   3-day recheck window.
5. A bill the recheck read again went to the committer even when nothing in it had changed.

## Decision

1. **Roll calls are read back from the raw store.** Before it fetches a roll call, the adapter
   looks up that URL's newest HTTP 200 in `ingest.raw_objects` from the last 30 days
   (`REUSE_DAYS`) and reads the body from the raw store, checked against its SHA-256. It is used
   only when its yeas and nays equal the ones the bill's BillStatus entry shows for that
   `VoteId`, so a corrected roll call is fetched again. The excused count is not compared, since
   the entry's copy is wrong (decision 0185). A body read back is not stored again (rule 3
   already holds for it). The run counts it as `votes_reused`.
2. **A bill is hashed before the committer.** Once a run, the runner reads every stored
   `content_hash` for this source and session in one statement. A bill that has been read is
   parsed and hashed the way `commit._write` does it (`normalize`, then `content_hash`). When the
   hash equals the stored one, nothing is stored and nothing is committed (rule 4). The run counts
   it in `unchanged` and `hash_skipped`. Any doubt sends the bill to `run_refs`, which stores it
   raw before it parses it (rule 3): a bill with no stored hash, or one that fails to parse. As in
   decision 0343, a skipped bill does not relink its casts and sponsors. The people import
   relinks them.
3. **Failed bills are retries, not changes.** A bill that fails is kept in the cursor's `retry`
   with the entry digest it failed on, an attempt count, and `quiet` when it failed in the
   backfill. It is counted as changed again only when its entry moves. A live run reads at most 5
   retries (`RETRY_PER_RUN`), fewest attempts first and then by bill. The rest are counted as
   `retries_waiting`. A quiet bill is written as a backfill whenever it commits (rule 5). The old
   cursor's `silent` list loads as quiet retries.
4. **The versions recheck is spread over runs.** Each bill read live keeps the day it was last
   checked. On each later day within 3 days (`RECHECK_DAYS`), a run reads its versions. In session
   a run rechecks at most 5 bills (`RECHECK_PER_RUN`), checked longest ago first. The daily run
   out of session rechecks every bill that is due. A versions list that changed goes with the
   bill when it is read again, so it is not fetched twice. One that did not change is not stored.
5. **A sweep is the backstop.** Each live run also reads the 3 bills read longest ago
   (`SWEEP_IN_SESSION`), skipping any bill read that day. The daily run out of session reads 50
   (`SWEEP_OUT_OF_SESSION`). Swept bills are written as live, so a change the entry did not show
   raises its events. With item 1 and item 2, a swept bill that did not change costs 2 requests
   and no writes. `run_live(..., sweep=N)` sets the size, and tests that count requests pass
   `sweep=0`.
6. **The poll body is parsed each run.** It is stored raw only when it differs from the body
   stored last. The cursor's `status_sha` now means "the last body stored", not "processed in
   full". Which bills are read is decided by each bill's digest, so the sweep, the retries and
   the recheck still run on a poll that did not change.

## Measured on the recorded fixtures

| Run (8 recorded bills) | Requests before | Requests after |
| --- | --- | --- |
| Poll unchanged, bills already read today | 1 | 1 |
| First run of a new day, poll unchanged | 2 | 8 (Sessions, poll, a 3-bill sweep) |
| One changed bill (HB 1001), with the sweep | 7 | 12 (5 for the bill, 6 for the sweep) |
| All eight read again, none changed | 25 roll calls + 16 others, 8 commits | 16, no commit, nothing stored |

The fixtures' "before" side drops two weeks of actions, so most roll calls of a changed bill are
new there. In a 5-minute live run, nearly every roll call of a changed bill is old, so a changed
bill costs about 2 or 3 requests in place of 2 plus every roll call it names (12 or more for a
bill late in the session).

## Consequence

- A typical in-session live run makes about 1 + 3 × (bills changed) + 6 (sweep) + up to 5
  (recheck) requests: 10 to 20 for 1 to 3 changed bills, about 15 to 25 seconds at the pacer's
  rate, and its writes are only those of the changed bills. A busy floor run of 30 changed bills
  is about 100 requests. The 150-second budget still applies, and the bills left over go first
  in the next run.
- The sweep reads every one of the 666 bills of 2026 once a day in session (3 bills × 288 runs
  is more than 666). Out of session it reads them about every two weeks.
- A failed bill costs at most 5 bill reads a run, not one per failed bill per run.
- The backfill is unchanged apart from reading roll calls back, which only helps a backfill
  started again. It is the cost the brief measured, and it runs once a session.
- No shared module, migration or schema change.
