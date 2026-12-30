# 0359 Nebraska live runs read only the bills the journal summary changed

- Date: 2026-11-29
- Task: K-281
- Number: 0359, assigned by the supervising session
- Builds on: decisions 0149 (fast adapter survey), 0150 (the framework), 0261 (the Nebraska fast adapter), 0310 (runs give their slot back), and the pattern of 0341 to 0344 (Colorado, Michigan, Kansas, Connecticut)

## Context

The owner wants every jurisdiction about 5 minutes fresh. Production showed about 7 Nebraska runs a day, each about 1,132 seconds, 204 requests, 72 bills changed, and 95 database connects, almost all `stopped_for_time`.

**These were backfill runs, not live polls.** `fast.run_cycle` sets its 900-second deadline only for a backfill (`BACKFILL_SECONDS`). A stopped run is therefore a chunk of the first load, and every bill in it is new, so it counts as changed. 204 requests at the site's `Crawl-delay: 3` is 612 s of waiting. The other ~520 s is first-time writes over the pooler: 72 new bills, each with its actions, versions, sponsors and roll calls.

**Change detection was already sound.** Checked on the recorded fixtures: a second run over the same pages counts every bill `unchanged` and writes no event, and the content hash is stable.

**The live path was slow because of what it read.** It was timed on fixtures with a synthetic floor day: the recorded April 8 and 9 lists in full (about 94 bills), and every bill they name served a page. With a clock advanced 3 s per request, so the 240 s `BUDGET` acts as in production, each in-session run made 88 to 98 requests (264 to 294 s of crawl delay). Every agenda and summary bill was read again whenever its last read was 10 minutes old, and the daily full pass took the rest of the budget. Parsing took 0.02 to 0.04 s a run and writes 0.3 to 1.3 s, so the fetches dominate, at 3 s each.

Checked on the site on 2026-11-29 (2 requests, the rule 13 User-Agent): a bill page sends no ETag or Last-Modified, and two reads differ only in the CSP `nonce` attribute. With the nonces taken out, both reads were byte-identical to each other and to the copy recorded on 2026-11-27.

Checked on the fixtures: every row of the journal summary CSV (`/calendar/summary.php?day=D&print=csv`) is a history row of that bill's page, for that journal day, with the same text once spaces are collapsed. That held for every summary row of the six recorded bills on April 8, 9 and 17. A row with no Document ID (the day's confirmations) belongs to no bill.

## Decision

1. **The summary is the change list.** Each live run reads the same 4 lists as before. For each bill in the two summaries (today and the weekday before), the runner keeps a fingerprint of its rows per journal day. It reads a bill's page only when the bill is new, or when the bill's rows for some day differ from the ones its committed page showed. Fingerprints are per day, so Friday's rows are not news on Monday, when Friday's summary becomes the one before.
2. **A page behind its summary is read again, with limits.** When a page does not yet show all of its summary rows, the bill is marked `lagging`. It is read again after `RECHECK` (10 minutes), at most `LAG_PER_RUN` (10) a run and `LAG_TRIES` (6) times in all. After that, the agenda probes and the sweep are left to catch it.
3. **The page fingerprint is the validator.** A page read is hashed with its nonces taken out (`page_fingerprint`, the first 16 hex characters of the SHA-256) and compared with the hash of the bill's last committed page. When they match, the page is the one already stored raw and committed, so nothing is stored or committed (rule 4), as with a 304. The runner parses it only to check its summary rows. When they differ, the page is stored raw before it is parsed (rule 3) and committed as before. The 4 lists are stored again only when one of them changed.
4. **A rotating sweep replaces the daily full pass.** Each live run reads the next `SWEEP_PER_RUN` (8) bills in document order. At 288 starts a day that is about 2,300 reads, so each of about 1,900 bills is read every day. Out of session, the one daily run reads `SWEEP_DAILY` (400), so every bill within about 5 days. The sweep passes over a bill read in the last hour or already read in this run. The sweep catches a change no list shows, such as a new text copy, a title, or an introducer.
5. **A few agenda bills are probed.** Each run reads `AGENDA_PER_RUN` (4) of today's agenda bills that were not read in the last 30 minutes, least recently read first. This covers a floor action that reaches the page before the summary lists it.
6. **Retries take turns.** At most `RETRY_PER_RUN` (5) failed bills are retried a run, in document order after the last one tried (`retry_after`). `retry_deferred` counts the rest. A failed bill loses its fingerprint, so its next read is a full one. A bill the backfill could not store is still retried as a backfill (rule 5).
7. **Votes.** A page's stored votes are read from the raw store in one query instead of two queries per vote. A vote new to a live run is recorded in `settling`, and the first sweep read of its bill within `VOTE_SETTLE` (2 days) fetches it once more, to catch a late correction. A vote the backfill stored is history and is not fetched again.

## Consequence

- **A quiet run makes 4 requests** (12 s) and writes only the run log and the cursor. A run with changes adds 1 request for each changed bill and new vote. On the synthetic floor day, a steady run fell from 88 to 98 requests (264 to 294 s) to 12 (36 s): the 4 lists and 8 sweep pages.
- **The first run of a floor day can still be large.** It reads every bill the summaries newly list; on the synthetic day that was 99 requests. The real summary fills during the day, so a run sees only the rows posted since the run before.
- **Freshness.** An action reaches `core.bill_events` at the first run after the summary lists it. With cron every 5 minutes, that is within about 5 minutes. If the page lags behind the summary, it is read again 10 minutes later. Decision 0261's 15-minute target is unchanged.
- **The cursor grows** by one 16-character hash per bill (about 1,900) and the summary fingerprints of up to about 200 bills: roughly 80 kB of JSON.
- **Risks.**
  - If the site starts sending another volatile value in the page, every read counts as changed and is committed in full. That is slower, but nothing is lost.
  - If the summary stops matching history text, its bills show as lagging (`lagging` in the run counts) and fall back to the agenda probes and the sweep.
  - A change outside the history waits for the sweep, up to a day in session.
- No migration and no shared module changed. Writing a changed bill still goes through the shared `commit_snapshot`. The backfill's cost (about 7 s a new bill over the pooler, and 95 connects for 72 bills) belongs to K-286.
