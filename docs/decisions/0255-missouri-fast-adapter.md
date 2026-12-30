# 0255: The Missouri fast adapter

- Task: K-126
- Date: 2026-11-26
- Builds on: decisions 0149 (fast adapter survey, MO row and section 1), 0150 (the shared
  framework), 0151 (the 5-minute Senate target), 0144 (Missouri substitutes key to the bill they
  name), 0014 (source precedence)

## Context

The owner approved the decision 0149 build order on 2026-11-26 and chose to build every adapter in
parallel. Open States scrapes Missouri about once a day. Both chambers publish free, keyless,
official data:

- The Senate's `BillTracking/Actions/DailyActions?selectedId=YYYYMMDD&year=&sessiontype=R` page
  lists every bill acted on that day, with that day's actions, in one request. It names House
  bills too (in Senate wording). Each Senate bill has a page, an actions table and a versions
  table on `senate.mo.gov`.
- The House publishes XML on `documents.house.mo.gov/xml/`: `<code>-BillList.XML`,
  `-CalendarList.XML`, `-UpcomingHearingList.XML` and one `<code>-HB<n>.xml` per bill (code `261`
  for 2026). Its `robots.txt` sets `Crawl-delay: 20` and asks for polls no more often than every
  half hour. A file it has not published comes back as an HTML error page with status 200.
  `house.mo.gov` itself is never fetched.

## Decision

1. **Sources and cadence.** The runner starts every 2 minutes. Each start reads yesterday's and
   today's Senate day lists. A list whose bytes are unchanged is skipped; otherwise each bill's
   card is compared with the last one seen, and only bills whose card changed are re-read.
   Senate bills are re-read from their Senate pages (three requests each). House bills on a card
   go to the front of the House queue. Every 30 minutes the three House lists are fetched with
   `If-None-Match`; new bills and every bill on the calendar or a hearing list join the queue.
   Each start drains the House queue for up to 90 seconds (about 4 bills at the 20-second delay),
   and the queue carries over in the cursor.
2. **Targets.** `ingest.freshness_targets` holds one row per adapter, so it says 5 minutes (the
   Senate). Spec section 5 states both: 5 minutes for the Senate and 1 hour for the House, in
   session. The House budget is about 120 to 150 bills an hour, so the 1-hour target holds only
   while the bills named by the Senate lists, the calendar and the hearings stay under about 60
   to 70 a half hour. Missouri calendars are usually well under that.
3. **What it writes.** Actions, versions, sponsors, titles and subjects, as the primary source
   for Missouri. It writes no votes: the pages give counts only, and count-only roll calls would
   hide Open States' named journal votes (precedence keeps the primary's rows). It writes no
   hearings in this task. House action text is built as Open States builds it
   (`Description - Comments - AYES: x NOES: y PRESENT: z`), and actors follow Open States' rules,
   so an action both sources hold has the same `action_hash` and is taken over without a new
   event.
4. **Identity.** Bill keys come from the chamber's own type and number and match
   `openstates_bill_key` (decision 0144). Entries of a type that is not a bill (the 2026 House
   list holds `HC 1`) are counted as `not_bills` and left out.
5. **Sessions.** Only the regular session (`R`). The session year turns over on December 1, when
   prefiling opens. A start errors, writes nothing and reports a partial run while the year's
   `core.sessions` row is missing, so prefiled bills wait for Open States to create the session.
6. **Backfill.** The first start (no cursor) reads both bill lists and works through every bill
   as a backfill (no events), within 270 seconds a start, saving the cursor every 10 bills. The
   whole session takes about 12 hours of starts, mostly the House's 20-second delay. A bill that
   fails during the backfill is retried and still written as a backfill.
7. **Failures.** A bill that fails to fetch or parse is rolled back and retried on later starts,
   up to 5 attempts. A page that no longer has the expected shape stops the bill with an error,
   never a guess.

## Consequence

- Senate actions reach `core.bill_events` within one start of the Senate posting them (well under
  5 minutes). House actions on calendared and hearing bills, and on any bill the Senate list
  names, reach it within the hour.
- The fixtures come from the 2026 session (May 13 and 14, and the November veto calendar).
  Posting lag, the 5-minute Senate target and the 1-hour House target need a live check in the
  2027 session, which starts on January 6, 2027.
- The cron line stays commented out in `infra/cron/crontab` until the owner says to deploy it.
