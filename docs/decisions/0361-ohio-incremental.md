# 0361 Ohio live runs read each bill when it is due

- Date: 2026-11-29
- Task: K-283
- Number: 0361, assigned by the supervising session
- Builds on: decisions 0231 (the Ohio fast adapter), 0151 (the day's calendars and agendas), 0342 (an unchanged history read stores nothing; retries take turns), 0310 (only a backfill run stops for time)

## Context

The owner wants every jurisdiction about 5 minutes fresh. The production numbers for `oh-solar` on 2026-11-29 were about 7 runs a day. Each took about 1,053 seconds and made 282 requests, with 91 bills changed, 10 database connects and `stopped_for_time`.

**Those runs are the first load, not live polls.** `fast.run_cycle` sets a deadline only for a `backfill` run (decision 0310, `KESTREL_BACKFILL_SECONDS` 900). The Ohio backfill saves its cursor every 25 bills and stops at the first save after 900 seconds. A run then writes 75 to 100 new bills, 3 requests each (91 × 3 + 3 = 276, close to 282). Every new bill counts as changed. The arithmetic gives about 3 seconds of requests and 8 seconds of writes per bill, so the writes dominate (K-286 owns that shared path).

**Change detection is sound.** On the recorded fixtures, `parse_bill` gives the same snapshot twice, and a second run over the same payloads changes no bill and writes no event (`test_the_same_payloads_twice_write_nothing`, K-114). No bill counts as changed when nothing changed.

**A live run is bound by its requests.** A local run against the fixtures used the full 2,688-row list, served each unrecorded bill from a recorded one, and modeled 1 request a second. Before this change, a run on the session day of 2026-11-18 made 242 requests in about 0.5 seconds of local work:

| Step | Requests |
| --- | ---: |
| List, calendar lists, meeting lists, calendar PDFs | 8 |
| Actions of the day's 135 calendar and agenda bills, every run | 135 |
| The rotation, until the run is 100 seconds old | 99 |

That is about 4 minutes a run at 1 request a second. Every one of those actions reads also wrote an `ingest.raw_objects` row and stored an object, even when the payload was unchanged. On a day with no calendar and no meeting, the 30-second rotation came to about 30 requests a run, every run, all day.

**SOLAR has no change feed.** These checks were made on 2026-11-29 at 1 request a second with the rule 13 User-Agent, in 8 requests:

- The general assembly index (`/api/v2/general_assembly_136/`) lists committees, meetings, journals, legislation, legislators, calendars, legislative days, committee days and subject indexes. None of these lists bills by last change.
- `/journals/house/` lists each day's journal with a `revno`. The journal record carries no actions. `/journals/House/<id>/actions/`, `/legislative_days/house/<day>/` and `/actions/` answer 404.
- A legislation list row's `revno` does not move with a new action. H.B. 405's row kept the `revno` of its 01_RH version after its November 18 passage and its November 24 Senate introduction (decision 0231, finding 2).

So no listing can say which bills changed. What can be cut is how often a bill is read that cannot have moved.

## Decision

1. **Read times, not a rotation.** The cursor keeps `read_at` for each bill (the minute a live run last read its actions) and `last` (the Eastern date of its newest action, from every actions read and every parse). A bill is read when it is due:
   - **Day bills** (on today's floor calendars or committee agendas): half of them a run, the longest unread first. Every bill last read `DAY_EVERY` (3.5 minutes) ago or more is included, with at most `DAY_CAP` (100) a run. With cron every 2 minutes, each is read about every 4 minutes. That still meets the 5-minute target.
   - **Active bills** (newest action under `HOT_DAYS`, 30 days, old, or not known): every `HOT_EVERY` (40 minutes), at most `HOT_CAP` (40) a run. This keeps spec section 5's 45 minutes for other actions.
   - **Idle bills** (every other bill, except adopted simple resolutions): every `COLD_EVERY` (20 hours), at most `COLD_CAP` (20) a run. A change on an idle bill is caught within a day. An idle bill acts mostly in committee, and then it is on that day's agenda, so a day bill.
   - Sweep reads still start only while the run is under `BUDGET` (100 seconds). The 30-second quiet-day budget is gone, because a quiet day now reads only the bills that are due.
2. **An unchanged actions read stores nothing.** When the payload matches the committed digest to the byte, the run writes no raw row and no object, as with a 304 (rule 4, decision 0342). A changed payload is stored at once, before the bill is fetched and parsed (rule 3).
3. **Retries take turns.** A live run retries at most `RETRY_PER_RUN` (10) failed bills, in bill order after the last one tried (`retry_after`). `retry_deferred` counts the rest. A retry entry queued by a list read keeps that row's `revno`, and the `revno` is committed when the retry succeeds. The next list read then does not fetch the bill again.
4. **Counts.** `actions_unchanged`, `hot_bills`, `day_deferred`, `sweep_deferred` and `retry_deferred` are new. `rotated` now counts sweep reads.

## Consequence

The new code ran on the same simulated hour, 30 starts 2 minutes apart, with 1 bill in 9 active:

| Run | Before | After, while the idle tier drains | After, steady |
| --- | ---: | ---: | ---: |
| Session day (135 day bills) | 242 requests, about 4 minutes | 92 | about 75 (5 fixed, 68 day, 9 active, 2 to 3 idle) |
| Quiet day | about 30 | 24 | about 17 |

- Local work stays under half a second a run. The run's time is its requests at 1 a second, plus a commit for each changed bill. An unchanged run writes only the list, the day's four lists and the run log.
- **The first live run after deploy** finds no `read_at`. It reads every bill under the caps: about 160 requests, then 60 a run for an hour, then 20 a run until the idle tier has been read once (about 2.5 hours at 2-minute starts). The production backfill must finish first. Its chunks are the slow runs above, and this change does not touch them.
- The cursor grows by about 100 kB (`read_at` and `last` for 2,688 bills). Michigan's cursor holds 120 kB of hashes (decision 0342).
- A change on an idle bill that comes without a list `revno` change and outside an agenda waits up to 20 hours. Such changes are rare: a discharge, a sponsor added without a new version, or a late governor's action on an old bill. The spec's Ohio row now says so.
- **Left for later.** Day bills are 68 of the 75 requests on a session day. A further cut would read an agenda bill only from its meeting's start time, and a calendar bill only from the chamber's convene time (`/legislative_days/<chamber>/` gives it). That needs the meeting times kept next to `fast.agenda.DayBills`, which is shared, so it is not done here.
