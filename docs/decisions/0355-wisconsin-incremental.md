# 0355 Wisconsin live starts read only what changed

- Date: 2026-11-29
- Task: K-277. Builds on decisions 0151 (today's bills on every start) and 0164 (the Wisconsin fast adapter), and follows the pattern of decisions 0341 to 0344.

## Context

In production on 2026-11-29, `wi-legis` made about 7 runs a day. Each one ran about 967 seconds, sent 231 requests, counted 182 bills as `changed`, and stopped at `stopped_for_time`.

We measured before changing anything.

- **No false changes.** Each recorded proposal page parsed twice gives the same `content_hash`, even with its roll calls given in another order. A second start over the same payloads writes nothing: 12 statements and 0 changed bills. With the page digests forgotten, all 11 bills are parsed again and come back `unchanged`, at about 10 statements a bill.
- **Those runs were the first backfill.** `run_cycle` sets `stopped_for_time` only on a backfill run, at its first saved cursor after `BACKFILL_SECONDS` (900). So the 182 `changed` bills a run were new bills being written for the first time, which is correct. That is about 2,749 bills over about 15 runs.
- **Where the backfill's time goes.** On the fixtures, writing a new bill takes 16 to 22 statements, already batched. Locally, writing takes 0.10 s of a 0.14 s backfill of 10 bills; fetching from the replay and parsing take about 0.01 s together. In production, 231 requests at 1 a second account for about 231 of the 967 seconds. The other ~736 seconds, about 4 seconds a bill, is the shared write path and the raw store (database round trips to the pooler and R2 puts). That is task K-286's code, not this adapter's.
- **The live start that follows was the real problem.** Once the backfill is done, each in-session start spent every request left of its 270-request budget on the rotation. On all 2,749 listed proposals, a quiet start sent 285 requests, because a 20-bill batch can run past the budget. That is about 4.8 minutes at 1 a second. Meanwhile a status move outside today's calendars and meetings waited up to an hour for the hourly proposal lists.

The site offers nothing cheaper. robots.txt disallows `/feed/`. A proposal page answers `If-Modified-Since` with 304, but its `Last-Modified` is the time of the request, so it says nothing about a change. Even if it did, a 304 still costs a request at 1 a second. The fiscal estimate and amendment lists (`/2025/related/fe`, `/2025/amendments`) only show whether a bill has any fiscal estimate or amendment at all.

## Decision

1. **The six proposal lists are read on every in-session start** (`LISTING_EVERY` 5 minutes, with the 2-minute jitter). A new proposal, or one whose status changed, is read on that start. A list with the bytes last read is not stored or parsed again, as before.
2. **The rotation becomes a small sweep.** A start reads `ceil(listed × elapsed / SWEEP_EVERY)` bills in number order, where `elapsed` is the time since the last start and `SWEEP_EVERY` is one day. It reads at least `SWEEP_MIN` (10), wraps at the end, and never goes past the budget. At 2,749 proposals and a start every 5 minutes that is 10 bills, so every bill is read within a day. After a long gap the sweep grows, up to the budget. Out of session a start still reads every bill once a day.
3. **Retries have a cap.** A start reads at most `RETRY_PER_RUN` (20) failed bills again, fewest attempts first. The rest wait, and their attempts do not count up. A bill is still reported and dropped at `MAX_ATTEMPTS` (6). A bill that failed in the backfill is still written as a backfill (rule 5).
4. Unchanged from before: new roll calls from both vote lists, every bill on today's floor calendars and committee meetings (decision 0151), roll calls already stored read from the raw store, and a proposal page with the bytes last committed is neither stored nor parsed.

## Measured on the recorded fixtures

A quiet in-session start over all 2,749 listed proposals, with no new roll call, no calendar, no meeting and no status move, 5 minutes after the last start:

| Start | Requests | Local time | At 1 request a second |
| --- | --- | --- | --- |
| Before | 285 | 0.09 s | about 4.8 min |
| After | 21 (5 day lists, 6 proposal lists, 10 swept bills) | 0.06 s | about 21 s |

A new roll call, a status move or a bill on today's calendar adds its proposal page (1 request), plus any roll call not yet stored. A floor day with 40 bills on its calendars is about 60 requests, about a minute.

## Consequence

- A status move or a new proposal is read within one start (about 5 minutes), down from up to an hour. A change that no list shows, such as a coauthor added or a fiscal estimate received, is read within a day by the sweep. It was about an hour before, when the rotation took the whole budget.
- The six lists are about 1 MB together, read every 5 minutes in session. That is 6 requests, at the 1 request a second rule.
- Rules 3 to 5 hold: nothing changes in how a page is stored, parsed or committed.
- The first backfill's speed is still set by the shared write path. Our recommendation for K-286 is in the K-277 pull request.
