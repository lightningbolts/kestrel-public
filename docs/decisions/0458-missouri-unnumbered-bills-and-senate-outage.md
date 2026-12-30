# 0458 The Missouri live run goes on past unnumbered bills and a Senate outage

- Task: K-399
- Date: 2026-12-03
- Builds on: decisions 0149, 0151, 0255 (the Missouri fast adapter), 0325, 0368

## Context

In production on 2026-12-02 and 03 (UTC), 156 of 717 starts of `mo-legislature` in 24 hours
failed, and none succeeded after 01:32Z on 12-03. Two causes:

1. From 21:00Z to 23:00Z on 12-02 the Senate's DailyActions page of December 2 (2027 session)
   listed six prefiled Senate bills (billid 994 to 999) with card number 0 and a header link of
   just `SB`. `parse_daily` raised `ShapeChanged: not a Missouri bill: 'SB'`, which failed the
   whole start. Such a bill cannot be keyed: the bill key needs its base number (AGENTS.md rule 6).
2. From 01:00Z on 12-03 the whole Senate BillTracking site answered 503. The start fetched
   yesterday's day page first, and the `FetchFailed` ended it, so the House lists and the House
   queue (`documents.house.mo.gov`, a separate host) were never read.

## Decision

1. **Unnumbered cards are left out and counted.** A day-page card whose number is 0 and whose
   link names a Missouri bill type with no number is skipped by `parse_daily` and counted in
   `DailyCards.unnumbered`; the runner adds it to the run's `unnumbered` count. The bill comes in
   when the Senate numbers it: its card then changes, and it is on the Senate bill list. A card
   whose number and link disagree (0 with `SB 12`, 12 with `SB`), a link that is not a Missouri
   type, a card with no link or action count, and every other check stay a `ShapeChanged`.
2. **The day count counts every card.** The page's "N Bills" counted the six unnumbered cards
   ("6 Bills" with six cards), so the count check still compares N with every card on the page,
   numbered or not. A page whose count and cards disagree still fails.
3. **A Senate day page that does not answer is logged, not fatal.** In `Cycle.senate_days`, a
   `FetchFailed` (an HTTP error), a URL error, a timeout or a dropped connection on one day's page
   goes into the run's errors with the page's URL, and the start reads the other day's page and
   then the House half. That day's held state is not touched, so the next start reads the page
   again and finds its changes. `fast.run_cycle` closes a run with logged errors as `partial`;
   no new status.
4. **No Senate bill is read in a start where a day page failed.** The Senate's day pages and bill
   pages are one site; while one fails, the others most likely fail too, and each failed read
   would use one of a bill's `MAX_ATTEMPTS`. So that start reads no Senate bill, the held retries
   included. A Senate bill that the other (working) day page named as changed is held in `retry`
   with zero attempts (or its attempts as they were), counted as `senate_deferred`, and read by
   the next start that reaches the Senate. Its day page's state was taken in, so without this the
   change would be missed. House bills keep their normal path.
5. **A changed shape stays loud.** A Senate day page that answers with a shape the parser does
   not know still raises `ShapeChanged` and fails the start, as before.

The cron line, the 2-minute cadence, the User-Agent and the 1 request per second pacing are
unchanged.

## Consequence

- During a Senate outage each start costs two Senate requests and then does the House's work;
  the run log shows `partial` with the two URLs until the Senate answers again.
- A prefiled bill appears in Kestrel when the Senate gives it a number, not before.
- If the Senate stays down a whole day, the oldest held day page drops out of the two-day window
  unread; the bill backfill and the House half still hold the other source of truth, and the
  next changed day page names the bills again.
