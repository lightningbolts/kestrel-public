# 0360 New York live runs fetch only what changed

- Date: 2026-11-29
- Task: K-282
- Builds on: decisions 0207 (the New York fast adapter), 0327 (the NY Senate API at 9 a second),
  0341 (Colorado: vote pages read back, retry cap, sweep), 0310 (runs give their slot back)

## Context

Over the 24 hours before 2026-11-29, `ny-nysenate` runs took about 928 seconds each, made about
268 requests, and counted about 217 bills as changed. They were not live runs. The run log on the
archbox (`~/logs/kestrel-cron/ny-nysenate.log`) shows each one as `backfill stopped for time`,
with `stopped_for_time` 1. They are the first load's 900-second chunks (`fast.BACKFILL_SECONDS`).
Run 7216 had 25,552 bills left and run 7723 had 24,702, so the load writes about 210 bills a run.
Every bill in a first load is new, so `changed` equals `parsed`. No bill was counted as changed
without a change.

The fixtures confirm it. The K-107 test that reads the same payloads twice writes nothing the
second time, and the K-282 test does the same through the committer under new code. Timed on the
fixtures against the local database, the committer took 79% of a backfill run and 72% of a live
run. Fetching took no measurable time (replayed), and parsing took 5% or less. A changed bill
costs about 23 SQL statements and a raw write. An unchanged one costs about 13. In production each
statement is a round trip to the pooled Supabase database. The process used 8 seconds of CPU in
15 minutes of wall time, so a production backfill bill costs about 4 seconds, nearly all of it
spent waiting on writes. The requests cost far less: about 215 Open Legislation calls at 9 a
second, about 24 seconds, and about 40 Assembly pages at 1 a second.

The live design already used a change feed (`bills/updates`). Three things kept it from being
near real time:

1. **No live run during a backfill.** A start with an open backfill ran only the backfill.
   About 120 runs remain, so the feed was not read for more than a day, and the same happens on
   any future first load.
2. **Repeated Assembly page fetches.** Every fetch of a bill with an Assembly vote action
   fetched its Assembly page again, at 1 request a second, even when the vote was months old.
   Every fetched bill was also stored and committed, even when nothing in it had changed. Open
   Legislation logs an update for parts this adapter does not read (memos, text), so bytes often
   repeat.
3. **No backstop for the Assembly page.** Open Legislation carries no Assembly roll calls, and
   its feed does not show when the Assembly posts one after the action. Nothing read the page
   again. A backfill failure that showed up in the feed was also written as a live bill, so its
   history could raise events (rule 5). Retries had no cap.

## Decision

1. **A live read runs between backfill slices.** While a backfill is open and its listing is
   read, each start first makes a live run (`ingest.runs.kind` 'live', so deliveries follow) over
   the update feed. It covers the bills the backfill already wrote, and new bills the listing did
   not have. Bills the backfill has not reached are left to it and counted as
   `updates_backfill_pending`. The start then backfills for `BACKFILL_SLICE` (240 seconds) and
   stops at a saved chunk with `backfill_left`. The cron timer starts every 2 minutes under
   `flock`, so the feed is read about every 5 minutes during a first load, which now takes about
   10% longer.
2. **Assembly pages are read back.** When a bill needs its Assembly page, the adapter looks up
   that URL's newest HTTP 200 in `ingest.raw_objects` from the last 30 days and reads the body
   from the raw store, checked against its SHA-256. It uses that body when the page was read more
   than 3 days after the bill's newest Assembly vote action (`ASSEMBLY_SETTLE_DAYS`). Otherwise
   it fetches the page. A page read back is not stored again and is counted as `assembly_reused`.
3. **The same bytes write nothing.** Before it stores a fetched bill, the adapter compares it,
   in one statement per batch, with the payloads its committed row came from. These are the
   Open Legislation response `core.bills.raw_object_id` points to, when this source stored it,
   and the Assembly page that run used, stored in that run or the newest one before it. When
   both match byte for byte, and the code version (`ingest.runs.code_version`) is the same, the
   bill is neither stored nor committed and is counted as `bills_same` (rule 4). A crash between
   the raw write and the commit leaves the committed row on its old payload, so the bill is
   written next time. A deploy makes every bill go through the committer again once, so a parser
   fix still reaches bills whose bytes did not change. Retried bills are always committed.
4. **Retries are capped and keep their kind.** A live run retries at most 10 failed bills
   (`RETRY_PER_RUN`), fewest attempts first, then in bill order. The rest are counted as
   `retries_waiting`. A bill that failed in the backfill is always written as a backfill, even
   when the feed shows it.
5. **A recheck catches late Assembly roll calls.** A bill whose Assembly page was fetched within 3
   days of its newest Assembly vote action enters the cursor's `assembly` queue. Each live run
   reads again up to 5 queued bills (`RECHECK_PER_RUN`), each at most once every 4 hours
   (`RECHECK_EVERY`), oldest check first. A bill leaves the queue 3 days after the action. Under
   item 2 such a page is fetched, and under item 3 it is written only when it changed.
6. **A sweep is the slow backstop.** Each in-session live run also reads the next 20 committed
   bills of the followed sessions in key order after the cursor's `swept` (`SWEEP_IN_SESSION`).
   The daily run out of session reads 300 (`SWEEP_OUT_OF_SESSION`). An unchanged bill costs one
   Open Legislation request (about 0.1 second) and writes nothing. A failure is logged and left
   to the next turn of the rotation.

## Consequence

- On the fixtures, a run whose feed shows no change makes 1 request and stores only the feed
  page. A run with one changed bill and one bill whose update changed nothing made 4 requests
  before (the feed, two bills, one Assembly page) and committed both. It now makes 3 and commits
  one (`tests/fast/test_k282_ny_nysenate_incremental.py`). The local run time fell from 40 ms to
  17 ms, and the SQL statements from 59 to 48.
- A typical in-session live run makes about 30 to 40 requests: 1 or 2 feed pages, the bills the
  feed shows (a few in 5 minutes on a normal day), a few Assembly pages for recent votes, up to 5
  rechecks and the 20-bill sweep. At 9 a second for Open Legislation and 1 a second for the
  Assembly, that is under 15 seconds of requests. Writes are needed only for bills that really
  changed, about 4 seconds each in production. That is well under 5 minutes, against no live run
  at all during the backfill.
- At a 2-minute cadence the sweep covers the roughly 25,500 bills of 2025-2026 in about two days,
  and in about three months out of session. The feed stays the main change list. A late Assembly
  roll call is caught within about 4 hours, through the recheck.
- The first load still writes bills at the shared committer's speed, about 4 seconds a bill.
  Making that faster is K-286's work on the shared write path, not this adapter's.
- The Open Legislation shapes in `tests/fixtures/ny_nysenate/shape/` are still hand-written
  (decision 0207). Byte-identical responses for an unchanged bill are expected from the API's
  documented response (no timestamp in the envelope), but not yet checked against it. If the bytes
  vary, item 3 never skips, and every such bill goes through the committer as before. That is
  correct, only slower.
- `run_live(..., sweep=N, backfill_slice=S)` sets both for tests. The K-107 tests pass `sweep=0`.
