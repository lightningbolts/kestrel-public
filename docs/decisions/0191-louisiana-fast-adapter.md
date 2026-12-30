# 0191: The Louisiana fast adapter reads the daily action PDFs and rotates the bill pages

- Task: K-134
- Date: 2026-11-27
- Builds on: decision 0149 (section 1 and the LA row), 0150 (the fast adapter framework), 0151,
  0014 (source precedence), 0003 (the fixture recording User-Agent)
- Owner's approval: the owner approved the decision 0149 order on 2026-11-26 and chose to build
  every adapter in parallel. Louisiana's sources are the Legislature's own free pages with no
  key, so rule 1 needs no further approval (decision 0092).

## Context

The Louisiana Legislature (`www.legis.la.gov/legis/`, documents under `legis.la.gov/LegisDocs/`)
has no change feed and no API. Each chamber posts a Daily Legislative Actions PDF
(`LegisDocs/<session>/lastlegs/h<MMDD>.pdf`, `s<MMDD>.pdf`) that names every bill it acted on
that day. Each bill has one page, `BillInfo.aspx?s=<session>&b=<bill>`, with its history, its text
versions, its authors and links to its vote PDFs. `BillSearch.aspx?s=<session>` lists each bill
type with its highest number, so one request lists every bill of a session (2,616 in 2026).
Neither host has a robots.txt (404).

K-134 asked whether the daily PDFs are rewritten during the day. If they are, polling them every
5 minutes gives a 15-minute target. If they are not, the adapter must add a rotation of bill pages
and the target is 1 hour.

## Findings

**The PDFs are written once, when the chamber adjourns, and not during the day.**

- A HEAD of all 87 daily PDFs of the 2026 Regular Session (on 2026-11-27) gives Last-Modified
  stamps after each day's adjournment: in the evening, or near noon on the Thursdays the chambers
  adjourned early (h0416 at 16:52 UTC, s0507 at 16:49 UTC). None falls in the morning of a
  floor day.
- Each file's Last-Modified equals its own PDF CreationDate to the second. h0512, for example, has
  Last-Modified 22:48:31 UTC and CreationDate 17:48:31 CDT. Its footer prints the 5:45 PM report
  time. The four recorded files agree (`tests/fixtures/la_legis/README.md`). A file rewritten during
  the day would carry a CreationDate earlier than its last write, or a later Last-Modified.
- Wayback Machine captures of the same daily PDF taken weeks apart have the same digest.
- A day not posted yet answers 404. The files carry IIS ETag and Last-Modified headers, and a
  conditional GET answers 304.

So the PDFs tell the adapter what changed **yesterday**, not today.

## Decision

1. **Source and target.** `la-legis` is Louisiana's primary source (decision 0014). Open States
   stays as the backstop. The freshness target is **1 hour in session**
   (`ingest.freshness_targets`, spec section 5, `fast/registry.py`).
2. **A live run** (cron every 5 minutes, `flock -n`) has a budget of `RUN_REQUESTS` = 270
   requests, about 4.5 minutes at one request per second (rule 12). In order:
   - **Daily PDFs.** A conditional GET of today's and yesterday's PDF of each chamber. A new PDF is
     stored raw, and the bills it names go to the front of the queue. That makes the evening's
     actions current within one run of the PDF's posting, even when the rotation is far away.
   - **The bill list.** `BillSearch.aspx`, stored raw only when it changed. A bill not seen before
     is queued.
   - **The rotation.** Every bill page of the sessions in progress, in list order, resuming
     where the last run stopped. 12 runs an hour × 270 requests is 3,240 requests, against 2,616
     bills plus each run's 5 list and PDF requests and the documents of changed pages
     (`test_a_full_turn_fits_the_freshness_target`). A full turn takes under an hour.
3. **Unchanged pages store nothing.** Each bill page is compared with the last one by SHA-256 (a
   16-character digest in the cursor). The same bytes are already in R2 under the same key, with
   their `ingest.raw_objects` row. So an unchanged page is treated like a 304: nothing is stored
   or parsed (rules 3 and 4). Storing every page would add about 62,000 raw rows a day in
   session with no new content.
4. **A changed page** is stored raw first (rule 3). Then the run fetches and stores the full
   document list behind any menu cut at 20 links (`BillDocs.aspx`), and every floor vote PDF the
   page lists. The bill then goes through `pipeline.commit.commit_snapshot`. The committer drops
   this source's votes that a snapshot leaves out, so each snapshot carries every floor vote.
5. **Settled bills leave the rotation.** A bill whose newest history row ends it leaves the
   rotation: an Act, a veto, a withdrawal, an effective date, a governor's signature, or
   a simple resolution adopted. A daily PDF that names it again brings it back (a veto override
   session, a correction).
6. **Floor votes.** Each "House/Senate Vote on ..." link is a roll call PDF. The parser reads the
   date and time and the YEAS, NAYS and ABSENT columns, with `Total -- N` as the reported count.
   pypdf's plain text merges the three-column roll ("Bagley Young"), so the roll is read in layout
   mode and each line is split on two or more spaces. `counts_match` is the vote-sum check. All 13
   recorded votes add up. The vote key is the document id (`la-legis:2026:vote:1472453`). The
   presiding officer appears as "Mr. President" or "Mr. Speaker", as the PDF prints him.
7. **Committee votes are not read.** `CommitteeVote.aspx` pages list committee roll calls in
   another shape. Open States does not read them either. The committee report still appears as a
   history row ("Reported with amendments (10-8)"). Reading committee votes is a later task.
8. **Dates.** History rows carry month and day only. The year is the session's year (a 2026
   session row is dated 2026). Louisiana sessions do not cross a year end. Dates are local to
   America/Chicago (rule 7).
9. **Shape changes fail loudly.** A history row or vote PDF of an unexpected shape raises
   `ShapeChanged`. The bill is retried for up to 10 runs (`RETRY_LIMIT`), then reported in the run's
   errors. A number with no bill behind it (the site's error panel) is skipped, not failed. A
   daily PDF number is only fetched when the bill list holds it.
10. **Backfill.** The first run, with no cursor, lists every bill of this year's and last year's
   Louisiana sessions (those the site has a code for: '2026' is `26RS`, '2025s1' is `251ES`) and
   commits them as a backfill run, 25 bills between cursor saves. It writes no events and no
   deliveries (rule 5). A bill that fails in the backfill is retried as a backfill. Out of
   session the runner reads once a day (`fast.is_due`).

## Consequence

- The cron line is in `infra/cron/crontab`, commented out. It stays off until the owner says to
  turn it on (decision 0149, section 1). The worker server Kestrel-1 is offline (Azure billing),
  so nothing can be deployed now either way.
- The 1-hour target cannot be checked live until Louisiana's next session. The 2027 Regular
  Session convenes in April 2027. Two things to check in that session: that an action reaches
  `core.bill_events` within an hour, and that the daily PDFs are still not rewritten during the
  day (compare a PDF's Last-Modified across two polls on one floor day). If they are rewritten,
  the target can drop to 15 minutes with no code change: the conditional GETs already run every
  5 minutes.
- No recorded bill had a menu cut short. The parser for the full list (`BillDocs.aspx`) is tested on
  HB 1's vote list, which the site serves whether or not the menu was cut.
- The fixtures were recorded with the decision 0003 User-Agent, because this box has no
  `KESTREL_BOT_DOMAIN` or `SCRAPER_CONTACT_EMAIL`. A live run refuses to start without both
  (rule 13).
