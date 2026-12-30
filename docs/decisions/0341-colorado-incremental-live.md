# 0341 Colorado live runs fetch only what changed

- Date: 2026-11-29
- Task: K-262
- Builds on: decisions 0257 (the Colorado fast adapter), 0326 (vote pages that cannot be read),
  0149 and 0150 (fast adapters), 0310 (runs give their slot back)

## Context

The `co-leg` live run of 2026-11-28 23:22 UTC (run 5329) took 36.7 minutes and made 1276
requests: 4 search pages, all unchanged, then 115 bills and 1272 bill and vote pages. Only 26
bills counted as changed. None of the 115 was a new change:

- The backfill before it (run 3156) failed 115 bills on the mixed voice vote shape that K-254
  later fixed. Each failed bill sat in the cursor's `retry` list, and every live run fetched
  every one of them again.
- A bill that failed in the backfill never reached `seen`, so when the listing showed it
  (26 of them were on the four pages read) the live run counted it as changed. It was then
  committed as a live bill, outside the retry list, and its history could have raised events
  (rule 5).
- Every fetch of a bill read every vote page it links, about 11 per bill here and 20 for a bill
  late in a session. A posted roll call does not change, so nearly all of those requests got
  bytes already in the raw store.

The listing itself already worked as designed: an unchanged search page costs one request and
stores nothing (decision 0257, item 3). The site has no conditional GET: every response carries
new form tokens, so its ETag changes on every fetch and it never answers 304 (0257). The fix
needed no new request to the site.

## Decision

1. **Vote pages are read back from the raw store.** Before it fetches a vote page that a bill
   page links, the adapter looks up that URL's newest HTTP 200 in `ingest.raw_objects` from the
   last 30 days (`REUSE_DAYS`) and reads the body from the raw store, checked against its
   SHA-256. Only pages not found are fetched. A page read back is not stored again (it was stored
   when fetched, rule 3) and the run counts it as `votes_reused`. After 30 days a page is fetched
   again the next time its bill is read, so a corrected roll call is still picked up.
2. **A failed bill is a retry, not a change.** A listed bill whose last action still matches the
   one it failed with stays in `retry`. Its backfill flag is kept, so a bill that failed in the
   backfill is written as a backfill whenever it commits.
3. **Retries are capped.** A live run retries at most 10 failed bills (`RETRY_PER_RUN`), fewest
   attempts first and then by bill number. The rest wait and are counted as `retries_waiting`.
4. **A slow sweep is the backstop.** A change the listing does not show, such as a roll call
   posted after the action that linked it or a sponsor added, is caught by a rotation: every live
   run also reads the next 10 committed bills in bill-number order after the cursor's `swept`
   (`SWEEP_IN_SESSION`). The daily run out of session reads 50 (`SWEEP_OUT_OF_SESSION`). Swept
   bills are written as live, so a missed change raises its events. Because their vote pages are
   read back, a swept bill costs about one request. A failure there is logged and left for the
   next turn of the rotation. The sweep does not retry it.

## Consequence

- A typical in-session live run makes about 15 to 20 requests, roughly 20 seconds at 1 request a
  second: 3 to 6 search pages (the bills acted on since the day before the newest action, a
  median of 67 a day in the 2026 session), about 1 to 2 changed bills with any new roll call,
  and the 10-bill sweep. A burst after a floor session (142 bills acted on in the busiest day of
  2026) stays near 90 requests. Out of session, the daily run makes one search request and 50
  swept bill pages. On the recorded fixtures, a run whose listing shows no change makes one
  request (`tests/fast/test_k262_co_incremental.py`).
- The sweep covers the 714 bills of the 2026 session about every 6 hours of 5-minute runs in
  session, and about every two weeks out of session.
- Run 5329's storm cannot repeat. The 115 bills, if they still failed, would cost at most 10
  bill pages a run, with their vote pages read back.
- `live.run(..., sweep=N)` sets the sweep size. The listing tests pass `sweep=0`.
