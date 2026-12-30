# 0354 Minnesota live runs fetch only what changed

- Date: 2026-11-29
- Task: K-276
- Builds on: decisions 0239 (the `mn-revisor` runner), 0149 and 0150 (fast adapters), 0310 (runs
  give their slot back), 0341 to 0344 (the Colorado, Michigan, Kansas and Connecticut passes)

## Context

Production, 2026-11-29: about 7 `mn-revisor` runs a day, each about 966 seconds, 257 requests,
257 bills counted as changed, and 3 database connects, nearly all with `stopped_for_time`.

- **Those runs are the first load, not live runs.** `run_cycle` gives a deadline only to a
  backfill run (`KESTREL_BACKFILL_SECONDS`, 900 by default), so only a backfill can stop for time.
  The runner was turned on after K-130, and its backfill reads every bill of the 2025-2026
  biennium (about 10,700 HF and SF numbers). Each bill is new to `mn-revisor`, so each one counts
  as changed. 966 seconds is the 900-second budget plus the rest of the 50-bill chunk under way
  when it ran out. At about 260 bills a run and about 7 slot turns a day, the load takes about 6
  days.
- **Unchanged bills are not counted as changed.** On the recorded fixtures, the same bytes parse
  to the same snapshot, and a run over unchanged payloads writes nothing (rule 4). The bytes
  compared are the API's raw XML. Two live fetches of HF 10 on 2026-11-29 were byte-identical
  to each other and to the fixture recorded on 2026-11-26. The API sends no ETag and no
  Last-Modified, and it has no list or change endpoint: `/bills/v1/`, `/bills/v1/94/2026/0/` and
  `/bills/v1/94/2026/0/HF/` answer 404 or 500.
- **Measured on the fixtures** (58 bills, local database, run by run; round trips counted on
  the pg8000 connection):

  | Run | Requests | Round trips | Changed |
  | --- | --- | --- | --- |
  | Backfill | 57 | 969 (about 21 a bill) | 47 |
  | Journal night (both journals new) | 63 | 1,994 (about 37 a changed bill) | 53 |
  | Quiet in-session run, before | 102 | 17 | 0 |
  | Quiet in-session run, after | 33 | 19 | 0 |

  Parsing all 58 bills takes about 0.03 seconds. **Writes dominate the backfill.** At about
  56 ms a round trip to the pooler, 21 round trips cost about 1.2 seconds a bill. Add one second
  of pacing for the request and the raw store put, and that is about 3.5 seconds a bill, which
  is the 257 bills in 900 seconds seen in production. A quiet live run is all fetch time: one
  second a request at the shared pacing.
- **The live run, once the load ends, was set to read too much.** Each bill a journal named was
  read again every 30 minutes for 6 hours, 13 reads in all. A session day's journals name a
  hundred or more bills, so every 15-minute run re-read about half of them. It also read 40 bills
  of a rotation. And a bill that acts during the day waited for the journal, which is posted
  that night or the next day, or for the rotation, which took about 2.5 days to come round.

## Decision

1. **Journal-named bills are read 4 times, not 13**: when the journal is read, then 30 minutes,
   2 hours and 6 hours after it (`PENDING_AFTER`). A pending entry from an older cursor keeps its
   journal time (its `until` less 6 hours).
2. **A hot rotation follows the bills that are moving.** Each live run asks core, in one query,
   for the Minnesota bills whose `last_action_on` falls from 2 days ago (`HOT_DAYS`) through today.
   A later date, such as an effective date ahead, does not count. It reads the next 25 of them
   (`HOT_PER_RUN`), keyed by bill in the cursor's `hot_after`. These are the bills that act again
   during the day, and the rotation reads them before any journal names them.
3. **The sweep is sized by time.** Every other known bill is swept in bill order, after the bill
   the cursor's `swept` names. A new bill does not shift the sweep, as the old index did. In session, a
   run sweeps enough bills to come round once every 24 hours (`SWEEP_CYCLE`) at the time since
   the last run, from 5 to 40 bills (`SWEEP_MIN`, `SWEEP_MAX`). At 5-minute runs and about 10,000
   bills, that is 35 a run. The daily run out of session still sweeps 600 (`ROTATION_IDLE`).
4. **Failed bills are retried under a cap.** A bill whose fetch or commit fails goes into the
   cursor's `retry` with its attempts, the year to try first, and a `backfill` flag when it
   failed in a backfill. A live run retries at most 5 (`RETRY_PER_RUN`), fewest attempts first,
   and counts the rest as `retries_waiting`. A bill is reported and dropped after 12 attempts
   (`MAX_ATTEMPTS`). A bill with the flag is written as a backfill whenever it commits (rule 5).
   The backfill moves past a failed bill instead of re-reading it on every start.
5. Nothing is read back from the raw store. A bill's XML can change at any time, so a stored copy
   cannot stand in for a fetch. The journals already use conditional GETs (decision 0239).

## Consequence

- On the fixtures, a quiet in-session run fell from 102 requests to 33: 2 index GETs and 2
  recent-journal GETs (all 304), 24 hot bills and 5 swept. A run whose indexes did not change, with
  no hot or sweep bills, makes 2 requests and stores nothing.
- At full size, once the load ends, a quiet in-session run should be about 70 requests: about 8
  conditional GETs, 25 hot bills, about 35 swept, and up to 5 retries. That is about 75 seconds at
  one request a second, and the requests no longer grow with how many bills the journals named.
  This is an estimate from the code, not a production measurement: Minnesota is out of session
  until January 2027. A run that reads a new journal also reads every bill the journal names,
  once.
- **Freshness.** A bill acting today is read once every (hot bills ÷ 25) runs. With 200 such bills
  and 5-minute runs, that is about 40 minutes. A bill no journal names is caught within a day.
  The 5-minute target is not reachable for every bill: the source has no change feed, and 1
  request a second allows about 300 bill reads in 5 minutes. Getting there would need an
  in-day list of bills that moved. The Revisor's `status_result.php` search might be one, but
  decision 0239 left its robots.txt question with the owner.
- **The backfill is unchanged and still runs about 6 days.** Its time is in the shared write
  path (about 21 round trips a bill), which K-286 owns, so this change does not touch it.
- `run_live(..., hot=N, sweep=N)` sets the two sizes. The tests pass 0 to isolate the journals.
