# 0351 Mississippi live runs fetch only what changed

- Date: 2026-11-29
- Task: K-273
- Builds on: decisions 0165 (the Mississippi fast adapter), 0149 and 0150 (fast adapters), 0310
  (runs give their slot back), 0341 (Colorado), 0343 (Kansas)

## Context

Over the 24 hours to 2026-11-29, `ms-billstatus` ran about 7 times. Each run took about 982
seconds and made 289 requests. Each counted 232 bills changed, opened 9 database connections,
and ended with `stopped_for_time`.

- **Those runs are the first load, not live runs.** `fast.run_cycle` gives a run a deadline
  only when its kind is `backfill` (`KESTREL_BACKFILL_SECONDS`, 900 s). `stopped_for_time` is
  set only when that deadline passes. 900 s of work plus the close is the 982 s. The adapter
  shipped on 2026-11-26 and 27, and its first run backfills every measure of 2026 and 20261E:
  4,124 measures and their roll calls. In a backfill every bill is new, so all of them count as
  `changed`. At about 232 bills a run, the load needs about 18 runs, about 2.5 days at 7 a day.
  We can read this from the code and the counts. We did not check it against the production
  database, which we do not query from a development session.
- **Unchanged bills do not count as changed.** On the recorded fixtures, the same 27 histories
  and 35 roll calls committed a second time give 27 `unchanged`, 0 `changed`, and no events.
  The existing test `test_the_same_payloads_twice_write_nothing` already checks this, so rule 4
  holds.
- **Writes dominate the time.** We profiled the fixtures against a local database:

  | Fixture run | Requests | SQL statements | Local time | Commit | Roll call parsing |
  | --- | --- | --- | --- | --- | --- |
  | Backfill, 27 new bills | 66 | 730 | 0.86 s | 0.44 s | 0.36 s |
  | List rebuilt, all 27 rows differ, no history changed | 31 | 299 | 0.57 s | 0.14 s | 0.38 s |
  | In session, one bill changed | 5 | 66 | 0.10 s | 0.07 s | 0.02 s |

  A new bill costs about 27 statements and an unchanged one about 11. Decision 0343 measured 56
  ms a round trip from the worker to the pooler. At that rate the 232 new bills of a production
  backfill run spend about 6 minutes in statements, plus their commits and reconnects. The run's
  289 requests at 1 a second take about 5 minutes. Parsing is under a second.
- **A live run was already mostly incremental.** It sends an If-Modified-Since GET for each
  change list (decision 0165). An unchanged list answers 304. A changed list is compared row by
  row against the digests in the cursor, and only the measures whose rows changed are read.
  Three gaps remained:
  - Every failed bill was retried on every run, with no cap.
  - A bill that failed in the backfill and then showed up as changed was committed as live, so
    its whole history could raise events (the Colorado bug, decision 0341).
  - Nothing caught a change the list row does not show, such as a cosponsor added. The row
    shows only the principal author.
  - In addition, a rebuilt list whose rows differ but whose histories do not sent every one of
    those bills through the committer.

## Decision

1. **`seen`: a digest per bill of the history body last committed without error.** It is the
   first 16 hex characters of the body's SHA-256. It is recorded only after the bill's commit
   succeeds, and it is saved with the cursor. A run that crashes therefore leaves no digest for
   a body it did not write. A bill whose roll call could not be read (`ShapeChanged`) gets no
   digest. A history fetched for a list change or for the sweep that matches its digest is not
   stored again, not parsed, and not sent to the committer (`history_unchanged`). The cost is
   its one request. Bills waiting for a roll call (`votes`), bills with a roll call just posted,
   and bills in `retry` skip this check and are always committed.
2. **A rotating sweep.** Every live run also fetches the next 15 bills of the watched change
   lists, in bill order after the cursor's `swept`, wrapping round (`SWEEP_IN_SESSION`). The
   daily run out of session fetches 100 (`SWEEP_OUT_OF_SESSION`). The sweep leaves out the
   bills that this run already reads and the bills waiting for a roll call. A swept bill whose
   history changed is written as live, so a missed change raises its events. A swept bill whose
   fetch or commit fails is logged, not queued: the next turn of the sweep picks it up.
   `live.run_live(..., sweep=N)` sets the size. The tests of list behavior pass `sweep=0`.
3. **Retries are capped.** A run retries at most 10 failed bills (`RETRY_PER_RUN`), fewest
   attempts first and then in bill order. The rest wait and are counted in `retries_waiting`. A
   failed bill whose list row changed is written anyway, outside the cap.
4. **A backfill failure stays silent.** A bill whose `retry` entry carries the backfill flag is
   written as a backfill even when its list row changed.
5. **One query per bill for stored roll calls.** `stored_bodies` reads the newest stored 200 for
   all of a history's roll call links with one `url = any(...)` query. The old code ran one query
   per link. It uses the existing `raw_objects_url` index.

There is no migration, and no shared module changed. Old cursors load as before: `seen` and
`swept` start empty.

## Consequence

- **Measured on the fixtures after the change.** A list rebuilt with every row changed but no
  history changed takes 30 requests and 16 statements, down from 31 requests and 299
  statements. Nothing is stored except the list, and nothing is committed. A quiet in-session
  run takes 17 requests: 2 304s and 15 swept histories, each one unchanged. A run with one
  changed bill takes 20 requests: the list, the bill's history and its new roll call, and the
  sweep. At 1 request a second, a typical in-session run is about 20 seconds plus a few hundred
  milliseconds of writes. A burst after a floor session (50 bills acted on, each with a new roll
  call) is about 120 requests, about 2 minutes. The backfill is unchanged: 66 requests and 710 statements for 27
  bills.
- **Sweep coverage.** At 15 bills every 5 minutes, the 4,116 measures of a regular session are
  covered in about a day, and in under 10 hours at the 2-minute cron. Out of session, the daily
  run makes 2 conditional requests and 100 history requests, and covers the session in about 6
  weeks. Little changes then.
- **The first sweeps after deploy.** The first sweeps after this change ship find `seen` empty.
  They commit each swept bill once, which costs about 11 statements per unchanged bill, and from
  then on skip it.
- **The backfill now in production** goes on from its saved cursor unchanged and records `seen`
  as it goes. Its speed is the shared commit path's (K-286).
- **A normalizer or `content_hash` change.** A history that stays byte for byte the same is not
  rewritten after such a change until the history changes. This is the same as decisions 0150
  and 0343.
- **Cursor size.** The cursor grows by one 16-character digest per bill, about 120 KB for a
  regular session. A test keeps it under 300 KB.
