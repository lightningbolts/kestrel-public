# 0245: Idaho from the Legislature's status list and bill pages

- Task: K-155
- Date: 2026-11-27
- Builds on: decision 0151 (the K-155 row), 0150 (the fast adapter framework), 0149 (section 1,
  the checklist every adapter follows), 0014 (source precedence)

## Context

Idaho comes only from the Open States scraper today, at about 6 hours. Decision 0149 set Idaho
aside because its statuses change only when the day's journals post. Decision 0151's audit found
that a 15-minute poll of the Legislature's one status list page still beats the Open States run
by hours on the same data, and added this task. The owner approved the decision 0149 build order
on 2026-11-26 and chose to build every adapter in parallel, one session per task.

### The live check (2026-11-27, about 1 AM Mountain, out of session)

- `legislature.idaho.gov/robots.txt` (Last-Modified 2026-02-20): the `*` group disallows only
  `/wp-admin/` (with `admin-ajax.php` allowed), the `/committee-calendar/action~*/` views, `/*/
  action~*/`, an exporter query and one JSON file. No `Crawl-delay`. `/sessioninfo/` is allowed.
  Several SEO bots get `Disallow: /`. `lso.legislature.idaho.gov` (MyBillTracker) disallows all
  and is not used.
- The list page, `/sessioninfo/2026/legislation/`, is 3.5 MB of HTML with 763 measures: H 489 to
  H 978, S 1221 to S 1454, and the resolutions and memorials. Each row has the number, a short
  title, the status ('H Jud', 'S 14th Ord', 'LAW', 'VETOED', 'ADOPTED', 'H FAILED') and a '+'
  mark on some rows. The page says the statuses are updated when the Secretary of the Senate and
  the Chief Clerk of the House publish the unofficial daily journals, at the end of each
  legislative day.
- Neither the list nor a bill page sends an ETag or a Last-Modified, so no conditional GET is
  possible. The WordPress frame around the list changes on every request (a nonce and the
  server's time): two fetches minutes apart differed in their bytes but not in their measure
  table.
- A bill page, `/sessioninfo/2026/legislation/H0500/`, about 90 KB, carries the sponsor, the
  title, links to the bill text and statement of purpose PDFs, and the history: one row a day's
  action, dated MM/DD with no year, a blank date meaning the day above, and each roll call inline
  with its counts and the members' last names.
- Free, keyless and the Legislature's own site (rule 1; decision 0092 pre-approves it).

## Decision

1. **`kestrel_ingest.adapters.id_legislature`**, source `id-legislature`, runs from cron every 15
   minutes under `flock -n` (the line is in `infra/cron/crontab`, commented out until the owner
   says so). It is Idaho's primary source in `fast.registry`; Open States stays as the backstop
   and fills only what this adapter lacks (decision 0014). Its freshness target is 15 minutes in
   session (`ingest.freshness_targets` and spec section 5), counted from the journal's posting.
2. **What it tracks.** Idaho's `core.sessions` rows named by a year (`2026`) from this year and
   last year, as the Open States backstop creates them. Idaho numbers each regular session's
   measures afresh (2025 ended at H 488 and 2026 began at H 489, but a 2025 bill does not carry
   over), and Open States names its Idaho sessions by year, so the key is (year, type, number):
   H 500 of 2026 is (2026, H, 500), the identifier Open States writes as 'H 500' (rule 6).
   Extraordinary sessions stay with Open States.
3. **A poll.**
   - One request for each tracked year's list page. The runner hashes only the measure table,
     from the first measure to the subject index. When the hash is the one it last stored, the
     poll stores nothing and parses nothing (rule 4), as a 304 would. Otherwise the whole page is
     stored raw first (rule 3), then parsed.
   - Each measure whose row (status, mark and short title) changed, or that is new, has its page
     read: one request at 1 request per second.
   - Each run also re-reads 2 measures, those whose row changed in the last 3 days first, then the
     longest unread, because some actions do not move the status ('Retained on calendar').
   - A quiet session poll costs one 3.5 MB request; at 4 an hour that is about 340 MB a session
     day of transfer, and nothing stored. A journal day with 100 changed measures costs about 100
     seconds of requests.
4. **The first run** with no cursor is a backfill of every measure of the tracked years: no events
   and no deliveries (rule 5). About 800 requests a year, so 27 minutes for two years, with
   progress saved every 25 measures.
5. **How the page is read** (`parse`):
   - The history row's date is in the session's year, in Idaho's time zone (America/Boise,
     rule 7).
   - The chamber of a row is not printed. It starts in the origin chamber. A row that begins
     'Received from the House' or 'Returned from Senate' is in the other chamber, and a row that
     sends the bill 'to Senate' or 'to House' moves the rows after it there. The stage machine
     reads these chambers.
   - Classes follow the row's words: introduction and first reading, referral to a named committee
     (not 'JRA for Printing', the 14th Order or enrolling), a committee report (favorable when it
     says do pass), second and third reading, passage, failure or adoption, delivery to the
     Governor, signature, veto and line item veto (a line item veto is also a signature: the bill
     is law).
   - A roll call ('PASSED - 68-0-2') is stored with counts aye, nay and absent (Idaho's third
     number is absent and excused) and each name as printed: 'Crane(12)' (a district) and
     'Coho(Lenney)' (an acting member) keep their brackets, and 'Mr. Speaker' is a name. Names
     that do not add up to the counts leave the casts out and fail the count check. Unnamed
     counts ('Rules Suspended: Ayes 65 Nays 0 Abs/Excd 5') and voice votes write no vote.
   - The roll call names and the floor sponsor line are kept out of the action's description.
   - The sponsor is the 'by' line: a committee is one sponsor, 'MONKS AND RUBEL' two.
   - A page in another shape raises `ShapeChanged`, and the run stops as failed without saving its
     cursor.

## Consequences

- An Idaho status change reaches `core.bill_events` within 15 minutes of the list page's update,
  instead of up to 6 hours. The journals still post at the end of the legislative day, so the
  gain is hours, not minutes.
- **Open States text.** The Open States backstop reads the same bill pages. If its action text or
  chamber for a row differs from this parser's, rule 8's `action_hash` will not match, and the
  backstop's copy of that row would be added as an action the primary lacks, with its own alert.
  No Open States Idaho data was available locally to compare. The first live run must compare the
  two on a few bills; if they differ, a later task aligns the text or stops the backstop's action
  writes for Idaho.
- Legislators are matched by name only through the committer. The last names with brackets need
  a member map (decision 0149 notes); until one exists the casts carry no person id.
- **Still needs a live run** (the worker server is offline, and Idaho is out of session until
  January 2027): the cron line, once the owner turns it on; the time from a journal's posting to
  the list page's update; the 2027 session's row name from Open States; the Open States text
  comparison above; and amended bills, whose engrossed text links were not in the fixtures.
