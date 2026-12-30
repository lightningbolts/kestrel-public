# 0342 Michigan feed gaps and retries without long runs

- Date: 2026-11-29
- Task: K-263
- Number: 0342, assigned by the supervising session (0340, 0341, 0343 and 0344 are held by the sibling sessions K-261, K-262, K-264 and K-265)
- Builds on: decisions 0149 (fast adapter survey), 0150 (the framework), 0161 (the Michigan fast adapter), 0310 (runs give their slot back)

## Context

The owner wants every jurisdiction about 5 minutes fresh. In the three days to 2026-11-29, Michigan's live runs averaged 94.5 minutes and 3,004 requests. `ingest.runs` shows what caused it:

| Run | Minutes | Requests | `retry` | `sweep_bills` |
| --- | ---: | ---: | ---: | ---: |
| 6022 | 106 | 4,003 | 1,000 | 0 |
| 6311 | 89 | 4,003 | 1,000 | 0 |
| 6669 | 180 | 4,002 | 1,000 to 1 | 0 |
| 7140 | 3 | 7 | 0 | 0 |

These runs were not sweeps. The backfill (run 4756) failed about 1,000 bills, on padded numbers (`2025-SB-0001`) and on a document listed twice. Both were fixed in K-253. A live run then retried every failed bill, with 4 calls each, and had no limit. Run 6669 was the run that finally read them all.

A sweep is the other way a run can grow. Every start more than 5 minutes after the one before it (`feed_gap`) queues a sweep. With the scheduler starved, that is nearly every start. The sweep reads in full every bill with an action in the last 3 days, plus every bill seen in the feed in that time. In 2025-2026, the busiest 4-day windows had 228 to 268 such bills (September 18, 2025, and July 3, 2026). That is about 1,100 requests, or 18 minutes, for each late poll.

Checked on the site on 2026-11-29, with the fixture-recording User-Agent, 5 requests at one per second:

- The LITWebServices operation list has no "changed since" call. The calls by date (`getMeetingsbyDateRange…`) are for committee meetings. `ListBillsCurrentlyInCommittee…` lists bills by where they are, not by when they changed.
- `billupdate.xml` still holds only its latest window (14 items, one build time). `RssFeeds/` answers 403, so no list of other feeds is published.
- GetHistoryActionsForBill answers `Cache-Control: no-cache,no-store` with no ETag or Last-Modified, so a conditional GET is not possible. HB 4961's history was byte-identical across two reads, and to the copy recorded on 2026-11-26. The body is stable, so its hash can serve as a validator.

## Decision

1. **The sweep is a queue in the cursor** (`queue`, `queue_full`). A daily sweep or a gap adds its bills to the queue: new listed bills first, then the rest in bill order, each bill once. Every live run works the queue after the feed and the retries, up to `SWEEP_BUDGET` (240) requests, about 4 minutes at one request per second. It saves the rest, and progress is saved every 25 bills. The next start goes on from the saved queue. A run that works a queue it did not add to reads no listings (`sweep_bills` 0). Out of session, a non-empty queue makes the next start due, as an unfinished backfill does (`fast.is_due`). A bill the feed or a retry reads in this run leaves the queue.
2. **A gap sweep reads the history first.** For each queued bill whose history hash the runner holds (`history`, the first 16 hex characters of the SHA-256 of the last committed GetHistoryActionsForBill body), the run reads only the history. If it matches to the byte, the bill needs nothing more, and the run stores nothing for it, as with a 304 (rule 4). Otherwise the bill is read in full and committed, reusing the history just read (3 more calls), so all 4 payloads are stored raw before the parse (rule 3). A bill with no hash (new, failed, or not yet committed since this change) is read in full.
3. **The daily sweep still reads its bills in full**, so a change outside the history (a title, a version, or a sponsor that no history line names) reaches Kestrel within a day, as before. Its queue is spread across runs by the same budget.
4. **Retries take turns.** A live run retries at most `RETRY_PER_RUN` (10) failed bills, 40 requests, in bill order, starting after the last one tried (`retry_after`). `retry_deferred` counts the rest. A thousand failed bills are all retried within about 100 starts, and no start is long.
5. **Hashes are kept only for committed bills.** A bill that fails loses its hash, so its next read is a full one. A new Legislature clears the queue and the hashes along with `known`.

## Consequence

- A normal run: 1 request with the feed unchanged, or 1 + 4 per bill in a new build (14 bills: 57).
- The worst live run after a gap: 1 feed + 2 listings + `RETRY_PER_RUN` × 4 + `SWEEP_BUDGET` = 283 requests, about 5 minutes, plus a feed build's own bills. The busiest recorded gap (268 bills) now costs 268 history reads plus 4 for each changed bill, spread over 2 runs when many bills changed, instead of about 1,100 requests in one run.
- A feed build is never delayed by a sweep: the feed's bills are read first, every run.
- When every history is unchanged, a gap costs one request per queued bill instead of four.
- The cost: up to 3,700 hashes in the cursor (about 120 kB of JSON) and a change outside the history that falls in a gap waits for the daily sweep. If the site starts putting a volatile value in the history body, every probe reads as changed and the sweep falls back to full reads under the same budget. That makes it slower, but nothing is lost.
- Decision 0310's backfill deadline is unchanged. The live caps here are request counts, not a clock, so a test can check them exactly.
