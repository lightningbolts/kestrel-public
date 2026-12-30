# 0974 A bill is not read again inside its own cycle

- Date: 2026-12-27
- Task: K-1198
- Builds on: decisions 0161 and 0342 (Michigan's sweep), 0461 and 0478 (the idle pace, the daily
  sweep between sessions), 0726 (the poller)

## Context

Ten state adapters made about two thirds of all requests in a week. Each reads bills again on a
cycle, because their change lists miss changes: over 14 days, 185 of Ohio's 273 changes and 443
of New York's 1,835 came in runs whose list showed nothing. Some read bills more often than the
cycle they document. The causes were sizes written for one run a day or for a full session list,
and a feedback loop in Michigan.

## Decision

A re-read becomes rarer only where the documented cycle already promised the slower rate, and only
after a read that succeeded. No cheap check, poll, cron line, hearing read or idle pace changes. A run
is still logged when it finds nothing, so every "As of" time and health check moves as before. Two
adapters change.

| Source | Before | After | Requests a week, before and expected | Why nothing is missed |
| --- | --- | --- | --- | --- |
| Michigan | A run of the sweep queue lasts about 300 s. The next start took that for a feed gap, queued the same bills, and read each in full (5 requests) because one flag covered the whole queue | Each bill carries its own mark (`full`), set once a day, so a gap adds history reads (1 request) and never repeats a full read. A run spends 60 requests on the queue, not 240 (`SWEEP_BUDGET`), and saves every 6 bills. A Legislature's last day keeps 240 (below) | 271,000; about 22,400 | The feed is polled at every start, and gaps, retries and a new biennium are handled, as before. Every bill still has its full read each day |
| Idaho, between sessions | 50 measures at every 5-minute start | Each measure once a Mountain day, on the day's first starts. Measures waiting for a retry go behind the others, and those whose backfill failed are left to their own silent queue. A year's last tracked day keeps the full rotation (below) | 99,300; about 10,300 | The size was written for one run a day. The list is still read at every start, and a changed row is read at once. A failed read clears the measure's read time, so the rotation returns to it that day even after its retries run out. In session nothing changes |

The expected figures are arithmetic, not measurements. Michigan: 3,200 requests on a calm day x 7.
Idaho: 1,475 listed measures (712 and 763) x 7.

Michigan's loop comes and goes. From December 19 to 26, 1,011 of its 1,013 gaps followed a run of 180
seconds or more, at about 50,000 requests on most days; on December 27 it had no gap and made about
4,000. So in a calm week this decision saves about 89,000 requests, all Idaho's, and Michigan's part
prevents the next loop. In 7 days Idaho re-read 99,300 pages: 99,271 were unchanged, and no bill
changed.

### Michigan's budget

The poller starts a run 2 minutes after the last one ended, and a start more than 5 minutes after the
last start is a gap. So a run must stay under 180 seconds, which is 144 requests at the 1.25 seconds
production takes. Below, a run is 1 feed read, 2 listings (only on a start that queues a sweep) and the
budget.

| Case | At 60 requests | At 240 requests (before) |
| --- | --- | --- |
| Start to start, working the queue | 63 x 1.25 + 120 = 199 s | 424 s: a gap every time |
| The same with a feed build of 14 bills (70 requests) | 286 s | 511 s |
| Daily sweep of 120 recent bills, 12 a run | 10 runs, about 33 minutes | 3 runs, about 17 minutes, if it did not loop |
| Daily sweep of 400 recent bills | 34 runs, about 1.9 hours | 9 runs, about 1 hour, if it did not loop |
| Probes of 120 bills after a real gap, 56 a run | 3 runs, about 6.5 minutes | 1 run, about 2.5 minutes |
| Probes of 268 bills, the busiest gap recorded | 5 runs, about 14 minutes | 2 runs, about 8 minutes |
| 400 bills in full on a site at 10 s a request | 34 runs of 750 s, about 7 hours | 9 runs of 2,550 s, about 6.5 hours, if it did not loop |

So the probes after a real gap end 4 to 6 minutes later than before. A budget of 100 would save about
2 of them, but a feed build of 14 bills would then make the next start a gap (336 s).

### Last days

Some work has no next day, so on these days the old amount of reading stays.

**Michigan, December 31 of an even year (Detroit time).** The first start of the new Legislature
clears the sweep queue. `origin/main` already loses these things there, and this decision leaves them
as they are:

- the bills still in the queue, above all when more than 48 wait for a full read at the last start;
- the last feed builds, if the first poll of the new year is the one that reads them: it keeps only
  the new Legislature's bills;
- any change to an old bill after its last read, unless the bill is waiting for a retry (retries
  carry over) or Open States brings it.

With 60 requests a run would read 12 bills where it used to read 48, and lose the others. So on that
day a run spends 240 (`LAST_DAY_BUDGET`), and a gap that comes while full reads wait is read in full,
as the queue-wide flag did. The day can loop as before: up to about 50,000 requests, once in two
years. One difference remains: if an outage starts on December 30 with the sweep unfinished and lasts
until the last minutes of December 31, the one run left reads as many bills as before but may read
different ones, and bills last active on December 27 may still be in the queue.

**Idaho, December 31 (Mountain time).** The year before the current one is tracked through that day.
Its measures are rotated all day, in the old order, up to 50 a start (14,400 requests, once a year);
the current year keeps the daily rule. If the source is out for all of December 31, a correction made
on December 30 after that day's read is missed, where the old rotation might have read it on
December 30.

## Left alone

- **North Carolina.** A one-request check of the bill page was built and withdrawn. A correction
  made only in the history feed would never have been read, and a run killed before it saved its
  marks could have hidden a change. It would have saved about 16,000 requests a week.
- **Nevada.** One pass an hour while prefiling was built and withdrawn. A failed bill waited for the
  next pass, and reading it sooner let failing bills hold back the others. It would have saved about
  14,000 requests a week.
- **Wisconsin.** One pass a day in session was built and withdrawn. A bill that ran out of retries
  could wait a second day. Between sessions it reads each bill once a day already.
- **Mississippi.** Passing over bills read that day was built and withdrawn. Production lists 4,128
  bills, so the sweep of 15 a run is already at its one-day cycle and there is nothing to save.
- **Massachusetts.** Ending the repeated retries of a failing bill was built and withdrawn. A bill
  that failed before it was ever stored belongs to no rotation, so those retries are its only way
  in. The hot bills are read once a run already, at the pace that detects changes.
- **Indiana.** Holding the hourly share to its cycle was built and withdrawn. It saved about 3%, and
  it could pull a whole group of bills into one run, which delays the hearings read after it.
- **Ohio.** Reading a lone calendar bill every other run was built and withdrawn. It could miss the
  last action before midnight, and saved at most one request a run. Decision 0361 found no list of
  actions.
- **New York.** Its sweep finds real changes and keeps its two-day cycle. Decision 0045 records that
  Open Legislation dropped `full=true` from bill listings on December 1, 2026, so no list request
  carries what the single reads carry.
- **Michigan's feed bills** (5 requests each). The feed gives every item the build's time and does
  not say which part changed, so no part can be skipped without losing a change.
- **Polling Michigan's feed during a sweep** was built and withdrawn. It moved the gap check into the
  run, with new cases at every clock and year boundary. Short runs make it unnecessary.

## Consequence

- A run that also reads a feed build of more than 16 bills, or many retries or meetings, can still
  last over 180 seconds and make the next start a gap. That costs one round of history reads, not
  the loop.
- On a site so slow that every start is a gap (over about 2.9 seconds a request), full reads still go
  first and end the same day. The history reads repeat for as long as the site is slow, in turn, 56 a
  start, and the queue never holds a bill twice. It empties when the site recovers, or at every start
  with 56 recent bills or fewer.
- A cursor saved before this change keeps its queue, and `queue_full` marks all of it.
