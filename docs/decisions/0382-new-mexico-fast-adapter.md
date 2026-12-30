# 0382: New Mexico from the Legislation Listing, measure pages and roll call PDFs

- Task: K-147
- Date: 2026-11-30
- Builds on: decision 0151 (the K-147 row), 0150 (the fast adapter framework), 0149 (section 1,
  the checklist every adapter follows), 0014 (source precedence), 0234 (a fast adapter that owns
  its state's actions), 0245 and 0352 (the Idaho runner and its page digest)

## Context

New Mexico comes only from the Open States scraper today, which reads the Legislature's Access
database dump. K-147 asked for a fast adapter on the Legislature's own site, `www.nmlegis.gov`:
the session folder listings for new versions and vote PDFs, a rotation of bill pages for
actions, and first a try of one `Legislation_List` postback that might return every bill's
action string and replace the rotation.

### The live check (2026-11-30, out of session)

- `www.nmlegis.gov/robots.txt` (HTTP 200, Last-Modified 2018): `User-agent: *` disallows only
  `/*.axd`. Googlebot is also kept out of `/signalr/`, and AhrefsBot gets `Crawl-Delay: 2`. No
  delay for other agents, so the runner keeps the default 1 request per second (rule 12). Every
  path the adapter reads (`/Legislation/`, `/Sessions/`) is allowed.
- Free, keyless, the Legislature's own site (rule 1; decisions 0092 and 0369 pre-approve it).
- **The shortcut works.** The Legislation Listing is an ASP.NET WebForms page. A GET returns the
  search form; one postback with the session in both session lists, all three categories, and
  2,000 rows a page returns every measure of the session: 812 rows for 2026, 1.8 MB, about 1.2
  seconds. Each row carries the id, the title, the sponsors and the coded action string
  (`[3] DP/a - PASSED/H (40-29)`). The first postback answered with the site's error page: the
  page's template keys its view state on an `__AntiXsrfToken` cookie. The page takes any token
  the client sends and sets none of its own when one is sent, so the runner sends a fresh random
  token with the GET and the POST (no cookie jar; nothing is kept).
- The listing's frame (the view state) changes on every request; the result table does not.
- **A measure page** (`/Legislation/Legislation?chamber=H&legType=B&legNo=9&year=26`, about 150
  KB) holds the title, the sponsors with their `SponCode`, the current location, the text panel
  (introduced text, committee substitutes, amendments in context, the final version, each with a
  posted date), and tabs for the sponsors, roll calls, committee reports, floor amendments, the
  Governor's messages and the actions. Each action prints a legislative day, a calendar day
  (MM/DD/YYYY) and the action in words. Its own view state and script links change on every
  request.
- **The session folders** (`/Sessions/26 Regular/votes/` and so on) are IIS directory listings
  with each file's modified time and size. The votes folder holds 276 roll call PDFs for 2026,
  named by measure and chamber (`HB0009HVOTE.PDF`, `HB0009SVOTE.PDF`, `HB0009FS1.PDF` for a
  Senate floor amendment), and four named by number (`010.084.PDF`).
- **The roll call PDFs** are one page each. The House prints YEA, NAY, PNV, EXC, ABSENT with an X
  under one column for each of 70 members, the date with the time, and the counts; the Senate
  prints YES, NO, ABS, EXC, REC for 42 members, a date with no time, the totals and PASSED or
  FAILED TO PASS. The House files one roll call under two names when it passes two measures
  together ('HOUSE BILLS 2 AND 3': `HB0002HVOTE.PDF` and `HB0003HVOTE.PDF` are the same PDF).

## Decision

1. **`kestrel_ingest.adapters.nm_nmlegis`**, source `nm-nmlegis`, runs from cron every 15
   minutes under `flock -n` (the line is in `infra/cron/crontab`, commented out until the owner
   says so). It is New Mexico's primary source in `fast.registry`, with `owns_actions` (decision
   0234): Open States words New Mexico's actions from its own table of the Legislature's codes,
   so its action hashes never match the site's words, and its copies would be duplicates. Open
   States stays the backstop for the rest and keeps the special sessions. The freshness target
   is 30 minutes in session (`ingest.freshness_targets` through migration `k147_nm_fast`, and
   spec section 5).
2. **The change list is the listing**, not a rotation. A poll is a GET of the form and one
   postback per tracked year. The runner hashes only the result table: an unchanged table stores
   and parses nothing (rule 4); a changed one is stored raw first (rule 3), then parsed, and each
   measure whose row (title, action string) changed, or is new, has its page read. The form is
   the postback's request token, not data, and is not stored.
3. **Two folder listings** a year, `votes` and `final`, wake what the action string can miss: a
   roll call PDF posted after its action, and a final version posted after the session. A new or
   changed line (time and size) wakes the measure its file names. A roll call filed by number is
   read once to learn the measure it names, and the answer is kept in the cursor. The version
   folders (`bills/house`, `bills/senate`, `Amendments_In_Context`) are not listed: a committee
   substitute or an amendment moves the action string, and memorials and resolutions use other
   folders anyway.
4. **A measure read** is its page plus each roll call PDF filed for it, as one raw object. The
   page is reduced to a digest from the content panel to the footer (the view state and script
   links left out), combined with the folder stamps of its roll calls. When that digest is the
   one last committed, nothing more is fetched, stored, parsed or committed (rule 4, as decision
   0352 did for Idaho). A rotation re-reads 10 measures a run in session and 50 out of session,
   those whose row changed in the last 3 days first.
5. **What it tracks.** New Mexico's `core.sessions` rows named by a year (`2026`) from this year
   and last year, as the Open States backstop creates them; the Governor acts for 20 days after
   sine die. The listing's session is '2026 Regular'. A tracked year the listing does not offer is
   skipped and counted.
6. **The key** (rule 6) is the session year, the type and the number: `2026/HB9`, identifier
   'HB 9'. New Mexico numbers each session's measures afresh. A committee substitute keeps the
   measure's number, and the star the listing prints before an id ('*HB 1', an emergency clause)
   is not part of the key. Memorials and simple resolutions (HM, SM, HR, SR) are
   `simple_resolution`.
7. **Dates** (rule 7) are the calendar days the page prints, Mountain dates. Some actions print
   none:
   - the prefile referral ('Sent to HPREF') before the first dated action takes the day the
     introduced text was posted;
   - 'Signed by Governor - Chapter 5 - Feb. 5' takes the day it names, in the session's year;
   - 'Vetoed by Governor' takes the date of the Governor's message, when one is posted;
   - any other ('Pocket Veto', 'Action Postponed Indefinitely', 'Signed by one or both houses',
     'Succeeding entries: H 2') takes the latest day the page shows before it: the earliest day
     it can have happened. A pocket veto is in fact the Governor's deadline, not the last
     concurrence; the page does not say.
   A House roll call's time is Mountain; the session's last House roll call, at 00:19 on
   February 19, keeps that date.
8. **Classes** follow the words: the first referral to a real committee in the origin chamber is
   the introduction ('Not Printed' is one too); HPREF and SPREF referrals are filings; 'Do Pass'
   reports are favorable committee passage, 'Do Not Pass but with a Do Pass recommendation on
   Committee Substitution' adds a substitution, 'Do Not Pass' alone is unfavorable; 'to fall
   within the purview of a 30 day session' (the Senate Committees' Committee in an even year) has
   no class; passage, failure, concurrence, floor amendments, signature (with the session law
   cite '2026 N.M. Laws, ch. 5'), veto and pocket veto, and 'Postponed Indefinitely' (deferral and
   failure). A committee is kept by its code ('HJC'), the only name the page gives it; fiscal for
   HAFC, SFC, HTRC and STBTC, rules for HRC and SRC, policy for the rest.
9. **Roll calls** (rule 9, section 6): each X goes to the nearest column heading of its own
   member's half of the line. YEA and YES are aye, NAY and NO are nay; PNV is not voting, EXC
   excused, ABSENT and ABS absent, and the Senate's REC (recused) is present. The casts must add
   up to the printed counts, or they are dropped and the vote fails the count check. A vote joins
   a measure only when its PDF names that measure (or none); one roll call under two names is one
   vote, keyed `nm-nmlegis:2026:H:44` (chamber and RCS number). A Senate file `FS<n>` is a floor
   amendment's roll call even when the PDF prints only the measure. The threshold is 'other': the
   PDF does not print the rule a roll call was held to.
10. **The first run** with no cursor is a backfill: no events and no deliveries (rule 5). About
    812 pages and 276 roll call PDFs for one year, so about 20 minutes, with progress saved every
    25 measures. Out of session it runs once a day.

## Consequences

- A New Mexico action reaches `core.bill_events` within a 15-minute poll of its posting, instead
  of waiting for the Open States run. A quiet in-session poll costs about 1.9 MB of transfer in 4
  requests and stores nothing.
- **Open States actions.** With `owns_actions`, the backstop writes no New Mexico actions. If the
  adapter stops, the actions stop with it until it is fixed; the health page shows it.
- **Members** are matched by name through the committer: the roll calls print last names, the
  sponsor list full names with a `SponCode`. A member map is later work.
- **Special sessions** stay with Open States: their folders are named irregularly ('25
  Special2'), and the listing names them differently.
- **Still needs a live run** (the session opens 2027-01-19): the cron line, once the owner turns
  it on; the K-147 timing checks (a vote PDF within 15 minutes, an action within 30), which wait
  for a session day; the listing's behaviour in a 60-day session with more than 2,000 measures
  (the runner stops with `ShapeChanged` on a paged answer rather than miss measures); and the
  2027 session's row name from Open States.
