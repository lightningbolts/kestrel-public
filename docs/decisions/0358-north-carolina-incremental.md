# 0358 North Carolina live runs keep going during the first load, and fetch only what changed

- Date: 2026-11-29
- Task: K-280. Follows decisions 0149 (change feeds), 0159 (the North Carolina fast adapter), 0310 (runs give their slot back) and 0341 (the Colorado pattern).

## Context

The owner wants every jurisdiction within about 5 minutes of its source in session. In production, over the 24 hours before 2026-11-29, `nc-ncleg` ran about 7 times a day. Each run took about 1,137 seconds and sent 223 requests, wrote 75 bills counted as changed, opened 32 database connections, and almost always ended with `stopped_for_time`.

Those were backfill runs, not live runs:

- `fast.run_cycle` sets a deadline (`KESTREL_BACKFILL_SECONDS`, 900 by default) only for a run of kind `backfill`. Only a backfill run can stop for time.
- The backfill writes the 2,342 bills of the 2025 session (`LastActionByYear`) in chunks of 25. It costs about 3 requests a bill: the history feed, the bill page, and about one roll call transcript. Three chunks of 25 bills is 75 bills and about 225 requests. The run stops at the first saved cursor after 900 seconds, which is the end of the third chunk, at about 1,137 seconds.
- 2,342 bills at 75 a run takes about 31 runs, about 4.5 days at 7 runs a day. A cursor with an open backfill is always a backfill run, so no live run read the action feeds during that time. That wait, and not the cost of a live run, is why changes waited hours.

The 75 bills are new bills written for the first time, not unchanged bills counted as changed. On the recorded fixtures, the same payloads parsed twice give the same `content_hash`, and the committer counts them `unchanged` with no events (rule 4, `test_k280_nc_ncleg_incremental.py` and `test_k112_nc_db.py`).

The live run was already incremental (decision 0159). It reads two chamber action feeds and fetches only the bills with an action id it has not seen. Two gaps remained. A change that comes with no feed action was never read: a cosponsor added, or an edition PDF or roll call row posted after its action. And every failed bill was retried on every run, with no limit.

### Where the time goes

Measured on the recorded fixtures (3 bills) against a local database. The database connection was the production one-Sync connection (`kestrel_ingest.db.connect`), so a round trip is counted as one flush. The times assume production pacing (the `www.ncleg.gov` Crawl-delay of 2 seconds and 1 request a second on `webservices.ncleg.gov`) and 56 ms per round trip from the archbox to the pooler.

| Run | Requests | Request pacing | Round trips (at 56 ms) | Parse |
| --- | --- | --- | --- | --- |
| Backfill, 3 bills, 12 roll calls | 18 | 33 s | 168 (9 s) | 0.02 s |
| Live, 3 bills changed | 11 | 19 s | 232 (13 s) | 0.01 s |
| Live, nothing new | 2 | 4 s | 33 (2 s) | 0 s |

Request pacing dominates: about 2 seconds per `www.ncleg.gov` request, plus the site's own response time. Database writes come second, at about 55 to 75 round trips for each bill written. Parsing costs almost nothing. The fixtures cannot measure ncleg.gov's response time or R2's put time, and those probably cover most of the rest of production's 15 seconds per backfill bill.

## Decision

- **A backfill gives every other start to a live run.** In session, when the last run was a backfill and the backfill is still open, the next start is a live run (the cursor's `last`). That live run reads the two feeds and writes the bills with new actions. It skips the bills the backfill has not reached yet and remembers their action ids. Those bills are written later as backfill, with no events (rule 5). Before this change they had no events during the first load either. Out of session, an open backfill takes every start, as before.
- **Backfill runs are shorter.** Progress is saved every 10 bills (`BACKFILL_CHUNK`, down from 25). A backfill run starts no new chunk after 300 seconds (`BACKFILL_RUN_SECONDS`). It ends as a normal run with the backfill still open and `backfill_left` in its counts, and the next start goes on from the saved cursor. The shared 900-second stop is unchanged and still applies.
- **At most 10 retries a run** (`RETRY_PER_RUN`), fewest attempts first, then by bill. The rest wait, counted in `retry_waiting`. A failed bill whose action ids are still in the feed window keeps coming back as new, as before. `MAX_ATTEMPTS` is unchanged.
- **One more read an hour after a new action** (`recheck`, `RECHECK_AFTER`, up to 10 a run). This catches an edition or a roll call row that the site posts after its action.
- **A rotating sweep.** Each live run earns sweep bills in proportion to the time since the last run: the stored bills (`core.bill_source_ids`, one query) times the elapsed time over a day. It carries the fraction over in `credit`, with at most one rotation and 12 bills a run. It reads the next bills after `sweep` in bill order. At a 2-minute cadence with 2,342 bills, that is about 3 bills a run, and every bill is read about once a day. A bill the run fetches anyway counts as swept. An unchanged sweep bill costs its history and its page, because its roll calls come from the raw store.

## Consequence

- **Before:** during the first load, a run sent 223 requests over 1,137 seconds, and no live run happened for about 4.5 days.
- **After, a quiet in-session run:** about 8 requests (2 feeds and about 3 sweep bills at 2 requests each), about 10 seconds of pacing, and about 90 round trips. That is about 15 to 20 seconds.
- **After, a run with 3 changed bills:** about 17 requests and about 45 seconds.
- **During a first load:** a live run follows each backfill run of about 5 to 6 minutes. How fresh the data stays then depends on how soon `kc-slot` gives the next start.
- The first load now takes more starts, about 20 to 30 bills each instead of 75, plus one live run between each pair. If starts are scarce, it takes longer in calendar time. The live runs are what the owner asked for.
- The production cursor is mid-backfill and has no `last`. Its next start is a backfill run, and the start after that is a live run.
- The sweep stores each payload it fetches as a raw object, and the committer decides whether anything changed (rules 3 and 4). It does not skip bills before the database the way decision 0343 does, because a handful of bills a run cost little.
- Not changed, and left to K-286, which owns the shared write path: about 55 to 75 round trips per bill written, and 2 for each payload stored. The cursor's `rolls` map holds every roll call of the session and is rewritten on every `save_cursor`. A shared per-key cursor store would cut that, but it needs a migration.
