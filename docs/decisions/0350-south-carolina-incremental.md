# 0350 South Carolina live runs fetch only what changed

- Date: 2026-11-29
- Task: K-272. Follows decisions 0149 (change feeds), 0150 (the fast adapter framework), 0170 (the South Carolina fast adapter) and 0310 (runs give their slot back). Same method as decisions 0341 to 0344.

## Context

The owner wants every jurisdiction about 5 minutes fresh. Production numbers for `sc-statehouse` over the 24 hours to 2026-11-29: about 7 runs a day, each about 850 seconds, 212 requests, 204 bills counted, 8 database connects, and almost every run with `stopped_for_time` 1.

Those were first-load runs, not live runs. `fast.run_cycle` sets the lease's deadline only when `kind == "backfill"`, so only a backfill run can stop for time. Decision 0170 sized the first load at about 3,500 bill pages, and the cursor saves every 25 bills, so the load drains at about 200 bills a 15-minute run. 212 requests fit that pattern: a few month reports read again on resume (2 each) plus 204 bill pages, one for each bill not yet committed. Those 204 bills had never been committed, so they were not false changes.

Checked on the recorded fixtures:

- Parsing the same report entry twice gives the same digest. A run with its digests and report hashes forgotten writes `unchanged` 6 and no events (K-133's idempotency test). A second run over the same payloads fetches only the two reports and writes nothing (rule 4). No unchanged bill counts as changed.
- Per bill committed, a run sends one request, stores one raw object, and runs about 18 SQL statements. On the local database the SQL takes well under 0.1 seconds a run, so network costs dominate in production. 850 seconds for 204 bills is about 4.2 seconds a bill. The bill page request accounts for about 1 second at 1 request a second. The rest goes on our own writes for that bill: the R2 put, the `ingest.raw_objects` row, the commit's round trips to the pooler, and reconnects after released waits (8 a run). Those writes run on the shared path that K-286 owns.

A steady live run was already incremental: two reports, then one page for each bill whose entry changed. Three pieces of waste remained:

1. **A recheck wrote even when nothing had changed.** Each bill a live run committed has its page read again an hour later. That read stored the page raw, wrote a raw object row and ran the full commit, even when the page had the same bytes. A due recheck or a pending retry also forced both reports to be stored again.
2. **A retry widened the window.** A failed bill's `on` day pulled the live window back to it, and the backfill stores a failed bill's latest action day, which can be months back. One failed bill from the first load made every later run read and store the whole session's reports (several MB each) until it was dropped after 6 runs.
3. **Nothing caught a late version.** A version printed more than an hour after its action waited for the bill's next action.

## Decision

- **Page fingerprints.** The cursor's `active` keeps, for each bill with an action in the last 14 days (`SWEEP_DAYS`), the SHA-256 of its page as last read, the day of its latest action, and when the page was read. A recheck reads the page and compares it. The same bytes cost one request and write nothing (rule 4). Changed bytes are kept and used by the commit, so the page is not requested twice, and they are stored raw before they are parsed (rule 3). An older bill leaves `active` once nothing waits on it, so the cursor stays small.
- **Reports read in place.** A report whose bytes match the last read of the same range is already stored (decision 0170). It is now parsed from the bytes in hand and not stored again, whatever is due.
- **A small sweep.** Each live run also reads up to 4 pages (`SWEEP_PER_RUN`) from `active`, least recently read first, each at most once in 20 hours (`SWEEP_AFTER`). This catches a version printed after the recheck within about a day while the bill is active. A page with the same bytes writes nothing. A changed page is committed live, so its new version fires its event.
- **Retries capped and read by day.** A live run retries up to 10 failed bills (`RETRY_PER_RUN`). It takes first those the window lists, then those with the fewest attempts. A failed bill over the cap waits, even when the window lists it. A retry the window no longer lists is read from its chamber's one-day report for its `on` day. That report lists the bill with its whole history and costs one request per chamber and day. The window is now always yesterday (or the last day read) to today. A bill the backfill failed is still written silently (rule 5).
- **A dropped bill stays dropped.** After `MAX_ATTEMPTS` (6) runs a failing bill is reported and dropped as before. Its entry's digest is now remembered and it leaves the sweep, so it is not fetched again on every run while the window lists it. A new action changes its entry and brings it back.

## Consequence

- Measured on the fixtures, before and after this change:
  - A quiet run with nothing due sends 2 requests and stores nothing in both versions (the same report range read again).
  - A run with one changed bill sends 3 requests and writes exactly that bill's events in both versions.
  - The recheck run after a live run of 6 bills sends 8 requests in both versions. Before, it stored 8 raw objects and ran 62 SQL statements. Now it stores 2 (the two reports, because the range moved past midnight) and runs 14.
  - A run with the sweep due sends 7 requests (2 reports and 5 pages) and stores nothing. Before, it sent 3 requests and stored 3 raw objects.
- A typical in-session run is the 2 reports, one page per bill that changed since the last run, the rechecks due, and up to 4 sweep pages. That is a few to a few tens of requests, and well under a minute at 1 request a second plus the report transfer. Every new action, sponsor and title still comes from the reports in the same run, and every new version from the page read of a changed bill, its recheck, or the sweep within about a day.
- Production's 850-second runs end when the first load finishes. This change does not shorten the first load: it still reads one page a bill (about 3,500 pages, decision 0170). The time per bill is mostly the shared write path. Recommended for K-286: commit a backfill chunk's bills in one transaction with multi-row inserts, send the R2 puts without waiting on each in turn, and keep the leased connection across a chunk's quick requests.
- At about 288 runs a day in session, the sweep reads up to about 1,150 small pages a day, at 1 request a second. Out of session it reads 4 a day, and `active` empties 14 days after the last action.
- Not changed here: prefiled measures for the next biennium. `session_year` moves to 2027 only on January 1, so a measure prefiled in December 2026 is first read when its next action falls in the live window. That is a session discovery question (decision 0325) for its own task.
