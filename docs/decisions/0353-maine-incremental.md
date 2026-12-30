# 0353 Maine live runs fetch only what changed

- Date: 2026-11-29
- Task: K-275. Builds on decisions 0171 (the Maine fast adapter), 0149, 0310 (runs give their slot back), 0343 (Kansas skips unchanged bills before the database) and 0166 (a list body that has not changed is treated as a 304).

## Context

The owner wants every jurisdiction about 5 minutes fresh. Over the 24 hours to 2026-11-29, `me-legislature` ran about 7 times a day. Each run took about 877 seconds and made 6 requests, with 374 bills `changed`, 6 database connects, and `stopped_for_time`.

The code shows what those runs were. `stopped_for_time` is set only on a backfill run (`fast.run_cycle` sets a deadline only when `kind == "backfill"`, at 900 seconds). The live path of decision 0171 already finds changes from the `StampID` and `RollcallID` feeds, and a quiet live poll costs 3 requests. So these were first-load backfill pages, not live runs walking the bills. Each run made 6 requests: LegislativeSession, Member, and four pages of 100 bills. It wrote the bills new (374 `changed` is correct, not a hashing bug) and stopped at the first saved cursor after 900 seconds. Each request outlasted the lease's 2-second grace, so the lease let go of its connection during each one. That gives the 6 connects.

We measured on the recorded fixtures against a local database with the production one-Sync connection (`kestrel_ingest.db.connect`), counting pg8000 flushes. We built a page of 100 bills from LD 127 and LD 323.

- **Parsing the same bill twice gives the same `content_hash`.** A second run over the same payloads wrote nothing (`test_the_same_payloads_twice_write_no_new_events`, K-139). Rule 4 held.
- **The database writes take the time.** Fetching and parsing do not. A page of 100 new bills took 2,941 round trips: 2,300 in the shared committer (23 a bill) and 600 in `ensure_me`. The `prepare` hook ran `ensure_me` for every bill, which is 6 statements and a commit each time. Parsing 100 bills took 0.07 seconds. At 1 request a second, the 4 to 6 requests are a few seconds plus the backend's response time. 374 bills at 29.4 trips each is about 11,000 trips in 877 seconds, about 80 ms a trip.
- **What decision 0171 lacked.** It had no backstop for changes that the feeds miss: a stamp edited in place keeps its ID, and a cosponsor can be added with no stamp. It read LegislativeSession and Member (2 requests, Member about 27 KB compressed) on every run with a change. It stored every change list raw on every poll, even an empty `[]` or the same governor's list. It retried every failed bill on every run. One bill that failed inside a 25-bill batch failed the whole batch, because `run_refs` wraps the whole ref in its `try`. The other 24 bills were then retried, and after 5 runs they were dropped unwritten, although nothing was wrong with them.

## Decision

1. **`ensure_me` runs once a run per legislature**, not once a bill. This saves 6 round trips a bill.
2. **An unchanged bill never reaches the committer.** The adapter's `parse` gets every stored `me-legislature` `content_hash` in one query a run (`core.bill_source_ids`). It drops a bill whose snapshot hashes the same after `normalize`, as decision 0343 did for Kansas. It also drops a bill already read in this run. The bill's read is still stored raw before parsing (rule 3). The run counts these bills in `unchanged` and `hash_skipped`. As in decision 0343, an unchanged bill no longer has its casts and sponsors relinked. The people import relinks those when it adds a member.
3. **A rotating sweep** reads the default legislature again by item id, as `live`. In session, each run reads the next `SWEEP` (25) bills in one request. A legislature of about 2,300 LDs is read through in about 92 runs, which is a few hours at the 2-minute cron. Out of session, the one daily run reads the whole legislature, 100 bills a request, up to 40 requests. Unchanged bills cost no round trip, so the sweep is nearly free. A changed bill is written and its events alert, because the change is new. The cursor keeps `sweep` (`session`, `after`). A short read wraps it to 0, and a new default legislature starts it over.
4. **The reference lists are read from the raw store.** The cursor keeps `reference`: the day, and the SHA-256 of the last LegislativeSession and Member bodies. On later runs the same day, the runner reads both bodies back from R2 under their object keys. If a read fails, it fetches them. If a bill names a member code that the stored Member list lacks, the runner fetches Member again once in that run (`members_refetched`), stores it raw, and parses with the new list.
5. **A change list with an unchanged body is not stored again.** The cursor keeps `feeds`: the SHA-256 of the last stored body of each list (`stamps`, `rollcalls`, `governor`). The same bytes are already in the raw store, as a 304 would say (decisions 0166 and 0343). The run counts these lists in `lists_unchanged`.
6. **Retries are single and capped.** Each run reads up to `RETRY_PER_RUN` (5) failed bills, fewest tries first, one bill a request. Bills over the cap wait, and their tries are not counted (`retry_waiting`). `MAX_ATTEMPTS` (5) still applies. A bill that fails alone no longer holds back the other bills of its batch. If a sweep read fails at commit, each bill it sent to the committer is queued for a single retry, and the sweep moves on. If the read itself failed, the next run reads the same bills again. Retries that a backfill queued are still written silently (rule 5). The sweep leaves every queued bill to the retry path, so a bill that the backfill could not write is never written as live.

## Measured on the recorded fixtures (local database, round trips counted)

| Run | Requests before | Requests after | Round trips before | Round trips after |
| --- | --- | --- | --- | --- |
| Backfill page of 100 new bills | 7 | 7 | 2,941 | 2,350 |
| Live run, 10 bills on the stamp feed (first run of a day) | 6 | 7 (3 lists, 2 reference, 1 batch, 1 sweep) | 566 | 518 |
| Same, a later run that day | 6 | 5 | 566 | about 510 |
| Quiet poll in session | 3 (no sweep) | 4 (3 lists, 1 sweep of 25 bills) | 29 | 26 |

At about 80 ms a trip, a typical run in session with 10 changed bills takes about 5 requests (5 seconds plus the backend's response time) and about 40 seconds of writes. A quiet poll takes about 4 seconds plus the backend's response time. Both finish well under 5 minutes. A first-load backfill page of 100 bills takes about 190 seconds, down from about 235. Each 900-second backfill run then writes about 470 bills instead of about 374.

## Consequence

- A change that the feeds miss is caught by the sweep within hours in session, and within a day out of session.
- A typical run in session reads the 3 change lists, one sweep page, one batch for each 25 changed bills, and up to 5 retries. On the first run of a day it also reads the 2 reference lists.
- The out-of-session daily run makes about 23 more requests (the full sweep) at 1 a second. Its bills are hash-skipped.
- The cursor gains `sweep`, `reference` and `feeds`. A cursor from before this change works as it is: its first run fetches the reference lists, stores each list, and starts the sweep at 0.
- **Left for the shared write path (K-286).** A new bill costs 23 round trips in `commit_snapshot`, and a changed bill with new actions and votes costs about 47. That is still most of a backfill run, and most of a live run with changes. We recommend:
  - batching each bill's statements (multi-row `VALUES` or `unnest` for each table, or one pipelined Sync for each bill);
  - a `try` around each snapshot in `run_refs` rather than around each ref, so that one bill's failed commit does not leave the rest of a batch adapter's read unwritten.
