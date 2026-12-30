# 0356 Utah live runs read only the bills that are due

- Date: 2026-11-29
- Task: K-278
- Builds on: decisions 0167 (the Utah fast adapter), 0151 (the Utah plan), 0045 (legislature
  keys), 0149 and 0150 (fast adapters), 0310 (runs give their slot back)

## Context

On 2026-11-29 the `ut-legislature` runs took about 1195 seconds each, with 49 requests, 49 bills
counted changed, 3 database connects, and `stopped_for_time`. Those are backfill runs, not live
ones:

- `run_cycle` sets a deadline only on a backfill run, so only a backfill can stop for time.
- A K-132 live run makes at most 26 requests (a budget of 25, plus a listing).
- A backfill run reads its bills in chunks of 25 and stops at the first saved cursor after 900
  seconds. That gives two chunks, 49 bills, and one connect per chunk's writes.

The 49 "changed" bills are each bill's first write. They are not unchanged bills counted as
changed. On the recorded fixtures:

- Parsing a bill twice gives the same `content_hash`.
- A second run over the same bodies with new ETags commits nothing: 8 bills, 0 changed, every
  transaction rolled back.
- A run that gets 304s writes only the run log and the cursor.
- The hash changes once per bill on the day after sine die, because the snapshot's
  `session_ended` flips. That is a real change, and it happens once.

Time per bill, measured on the fixtures against the local database:

| Step | Time per bill |
| --- | --- |
| Parse | about 1 ms |
| First write | about 20 ms (31 statements) |
| Unchanged commit | about 4 ms |
| Fetch | 10 s, the site's Crawl-delay |

So fetching dominates by more than 400 to 1. Production spends about 24 seconds a bill. The
likely cause is shared pacing. Utah's version texts are on the same host
(`le.utah.gov/Session/...`), so the text workers and the bill runner share its one request
every 10 seconds through `ingest.host_pacing`. This could not be confirmed from the repo.

The K-132 live run had two problems:

- **It starved bills on busy days.** The watch set took calendar bills in bill-number order,
  then recent bills, up to 25. In session, 60 or more bills sit on floor calendars on a floor
  day, so every run read the same 25 bills. The rotation got no requests. Every other bill
  went unread for the whole day, except a new version that the hourly listing showed.
- **It spent the whole budget on quiet days.** The rotation filled every spare request, so a
  run always made 25 requests, about 250 seconds, close to the 5-minute interval.

le.utah.gov has no keyless list of bills by last action. A survey on 2026-11-29 found:

- `billlist.jsp` shows only new bills and new versions.
- The bill search (`billsintro`) is a form.
- `DynaBill/BillList` answers 404.
- `sitemap.xml` has no `lastmod`.
- `passedbills.asp` lists only passed bills.

The glen `billlist`, which needs the Legislature's free key, is the only list with every bill's
update time.

## Decision

1. **A live run reads the bills that are due.** Each bill has a re-check interval from what its
   last JSON said:

   | The bill | Checked every |
   | --- | --- |
   | On a floor reading calendar, or on a committee agenda for today | 5 minutes |
   | Watched by a customer | 10 minutes |
   | Has an action in the last 24 hours | 15 minutes |
   | Has an action in the last 7 days | 2 hours |

   - A bill is due when its last check, a 200 or a 304 stored as `seen` in the cursor, is at
     least its interval old, less one minute for cron jitter.
   - The most overdue bills come first, by age divided by interval, so a crowded calendar
     shares the budget instead of starving the rest.
   - A bill with none of these is not due.
   - A cursor from before this change uses its `checked_at` for every bill's `seen`.
2. **The sweep is the backstop.**
   - Every live run without the key also reads the 4 bills checked longest ago
     (`SWEEP_IN_SESSION`), and the daily run out of session reads 50.
   - Its slots are kept even when due bills would fill the budget.
   - A bill filed with the Lieutenant Governor, or filed as not passed, is swept at most every 3
     days (`FINAL_RECHECK`).
   - With the key, glen gives every bill's update time, so there is no sweep (decision 0167).
3. **Retries are capped.**
   - A live run retries at most 5 failed bills (`RETRY_PER_RUN`), fewest attempts first. A bill
     that fails 6 runs is reported and dropped, as before.
   - A bill that failed in the backfill is kept in the cursor's `silent` list until it commits,
     and it is written as a backfill. Its history raises no events (rule 5).
4. **A run is capped.**
   - In session, a live run makes at most 20 requests (`CYCLE_REQUESTS`) and starts no bill
     after 240 seconds (`LIVE_SECONDS`). The daily run out of session allows 60 requests and
     900 seconds.
   - A bill the run did not reach keeps its old `seen`, so the next run reads it first.
   - Retries and queued bills keep at least 5 requests when any wait (`QUEUE_MIN`).
5. The listing, glen, conditional GETs, the backfill, and the raw store are unchanged. Each
   bill is one JSON file with no sub-pages, so there is nothing more to read back from the raw
   store.

## Consequence

- **Before, on the recorded fixtures.** Five minutes after a backfill, a run read all 7 bills, a
  304 each: 7 requests, about 70 seconds.
- **After, on the recorded fixtures.**
  - The same run reads the calendar bill and the 2 open bills the sweep picks: 3 requests,
    about 30 seconds.
  - A run with nothing due and no listing due makes no request.
  - A run with only the hourly listing makes 1 request.
- **A simulated floor day over all 1,016 bills of the 2026 session.** The day has 60 bills on
  calendars, 150 acted on that day, 250 in the week, and 250 filed (simulated with `plan`
  alone, no database).
  - Before: every run made 25 requests (about 250 seconds). The same 25 calendar bills were read
    every 5 minutes, and 991 bills were not read all day.
  - After: every run makes 20 requests (about 200 seconds). The median gap between checks is
    30 minutes for calendar bills, about 95 minutes for bills acted on that day, and about 7
    hours for quiet bills. Every open bill is checked about once a day or more often.
- **What 5 minutes needs.** At the 10-second Crawl-delay, a 5-minute cycle holds at most 30
  requests. Keeping a few hundred active bills within 5 minutes is not possible without a
  change list. The glen `billlist` with `UTAH_API_KEY` is that list: one request an hour names
  every changed bill. The owner should request the free developer token (decision 0045). Until
  then, only the 20 or so most overdue bills each run are within minutes.
- **One-time cost after the deploy.** The first live runs on an old cursor treat every bill as
  last checked at the cursor's `checked_at`, then spread out by interval.
- **Tests.** `run_live(..., sweep=N)` sets the sweep's size, and `clock=` times the run. Two
  K-132 tests counted 7 bills read 5 minutes after the backfill, which was the old rotation.
  They now check that every bill the run read was a 304, or an unchanged commit.
