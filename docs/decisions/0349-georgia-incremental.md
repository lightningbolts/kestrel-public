# 0349 Georgia live runs fetch only what changed

- Date: 2026-11-29
- Task: K-271
- Builds on: decisions 0309 (the Georgia fast adapter), 0149 and 0150 (fast adapters), 0310
  (runs give their slot back). Follows the pattern of 0341 (Colorado), 0342 (Michigan), 0343
  (Kansas) and 0344 (Connecticut).

## Context

The owner wants every jurisdiction within about 5 minutes of its source. The `ga-legis` numbers
for 2026-11-29 showed about 7 runs a day. Each took about 962 seconds and made 190 requests, with
179 bills counted as changed, 18 database connects and `stopped_for_time` set.

Those are not live polls. `fast.run_cycle` gives only a backfill run a deadline
(`KESTREL_BACKFILL_SECONDS`, 900 seconds), and a run stops at the first saved cursor after it.
The adapter saves every 25 bills (`BACKFILL_CHUNK`), so 900 seconds plus the chunk in flight
gives about 962. The runs are the first backfill of the 2025-2026 session, which has 5,480
measures (`resultCount` of the recorded search page). Each bill in that backfill is a first write
from `ga-legis`, so "changed" is correct for it.

Change detection was checked on the recorded fixtures. Each of the 15 recorded bills parsed twice
gives one content hash. A run over the same payloads, with the cursor's markers and page digests
cleared, commits all 15 as unchanged and writes no event. No bill is counted as changed when
nothing changed.

The time goes to our own writes, not to fetches:

- **Production.** 190 requests at 1 a second is about 190 seconds of a 962-second run, so about
  770 seconds, or 4.3 seconds a bill, is database work.
- **Fixtures, against the local database.** The silent backfill of 15 bills and 6 roll calls
  spent 0.12 seconds in `commit_snapshot` and 0.06 in `commit_bill_votes`. It spent 0.013 in the
  raw store and 0.005 in parsing. That is 255 statements for 15 new bills (about 17 a bill),
  91 for the roll calls, and 50 for the raw store.
- **Why production is slower.** Through the transaction pooler each statement is a network round
  trip, and a backfill bill pays about 20 of them.

The live poll itself already used the search listing: a page with the same bytes is not parsed,
and a bill is fetched only when its row's marker changed. Four parts of it still cost more than
they need to, or could make one run very long:

1. **The daily recheck.** The first sweep of each day was a full sweep (every page stored and
   parsed again) plus a detail fetch of every bill whose status moved in the last 2 days. In
   session that is hundreds of bills, all in one live run, which has no time budget. Every start
   behind it waits on `flock`, the vote lists included.
2. **No cap on changed bills.** A sine die burst of a few hundred changed rows was committed in
   one run.
3. **No cap on retries.** Every failed bill was retried by every live run.
4. **Retried roll calls were fetched again.** A roll call on a bill core does not hold yet was
   fetched from the site by every start, up to 84 times, though a posted roll call does not
   change.

The search sweep ran every 6 minutes, so a status change could wait 6 minutes plus a run.

## Decision

1. **The rotation replaces the daily recheck.** Each sweep reads again `ROTATE_IN_SESSION` bills
   (3), or `ROTATE_OUT_OF_SESSION` (50) on the one daily run out of session. It takes them in
   legislation-id order after the cursor's `rotated`, and wraps. It draws from `recent` while
   that holds any bill: the bills whose status moved in the last `RECHECK_DAYS` days (2), kept
   from the rows of changed pages. A bill's row changes when its status does, so every such
   bill shows up there. When `recent` is empty, it draws from every bill of the session. A
   rotated bill is committed as live, so a change its row did not show (a new version under the
   same status) raises its events. A rotated bill that fails is logged and read again on the next
   turn; it does not go to `retry`. The full sweep stays only to seed `recent` once, for a cursor
   from before this change.
2. **Changed bills are queued.** A bill whose row marker changed goes to the cursor's `queue`,
   with its new marker. A run commits at most `BILLS_PER_RUN` (60) of it, oldest first. The rest
   wait for the next run, and a search page that is unchanged by then does not lose them.
3. **Retries are capped.** A live run retries at most `RETRY_PER_RUN` (10) failed bills, fewest
   attempts first, then by id. The rest are counted as `retries_waiting`. A bill that failed in
   a backfill is still committed silently (rule 5), and `MAX_ATTEMPTS` still applies.
4. **A retried roll call is read back from the raw store.** The run takes the newest HTTP 200 of
   its URL from `ingest.raw_objects` (the last `REUSE_DAYS`, 30), reads the body from the raw
   store and checks its SHA-256. A copy that is missing or does not match is fetched again. The
   run counts these as `vote_details_reused`.
5. **The search sweep runs every other start** (`SWEEP_EVERY`, 4 minutes less 30 seconds of cron
   jitter). A status change lands within about 5 minutes: up to 4 minutes to the next sweep,
   plus about 30 seconds of fetching.
6. `ensure_session` runs when the session list is read (once a day) or when a session is first
   seen, not at every start.

## Consequence

On the recorded fixtures (one search page):

| Run | Before | After |
| --- | --- | --- |
| Live poll that finds HB 1409's veto | 16 requests: 9 bill pages, 8 of them the daily recheck; 102 statements in `commit_snapshot` | 10 requests: the changed bill and 3 rotated; 62 statements |
| Quiet sweep | 5 requests: the retried roll call fetched again | 4 requests with the rotation off (`test_a_listing_with_no_change_fetches_no_bill_page`), 7 with the default 3 rotated bills |
| Start between two sweeps | 4 requests | 3 requests: the token and the two vote lists |

Estimated in production, with the session's 22 search pages:

- **A sweep start:** about 30 requests and 30 seconds of fetching (23 search requests, the two
  vote lists, 3 rotated bills), plus about 4 seconds of writing for each changed bill.
- **A start between sweeps:** 3 requests.
- **The first run of a day:** the same as any other start. Before this change it read every
  recently moved bill, often hundreds of requests and more than 10 minutes in session.
- **A sine die burst:** capped at 60 bills a run, about 5 minutes.
- **Coverage of the rotation:** in session, 3 bills each 4 minutes is about 1,000 bills a day.
  That covers the recently moved bills of any day in the 2025-2026 session.

The backfill is unchanged and stays slow, about 4 seconds a bill, because its cost is the shared
write path. K-286 owns that path. Two changes there would help, and every fast adapter would gain
from them:

- write a bill's actions, sponsors and versions in multi-row statements, instead of one round
  trip each;
- let a backfill commit several bills in one transaction.

While a session's backfill is open, the whole run is a backfill and no other session is polled
live. That matters only when a new session appears beside one already polled. A new session's
prefiled bills are few, so its backfill is short, and this change leaves that as it is.

The site may offer a search sorted by status date. If it does, a sweep could read one page
instead of 22. That needs a look at the site's JavaScript and a new recorded fixture, so it is
left for later.
