# 0565 Hearings for Nebraska, New Hampshire, New Mexico, Rhode Island, Vermont and Wyoming

- Date: 2026-12-05
- Task: K-515
- Builds on: decisions 0149, 0150, 0461, 0506, 0522

## Context

`core.hearings` held zero rows for 38 of 54 legislatures because hearings reach it only from fast
adapters; Open States events are never scraped or normalized. The owner chose the adapter route:
each legislature's own official, free, public source, read by its own adapter. This task covers
six states in one group, a short section each, with no migration.

Every state that has a usable source writes standalone meetings through
`pipeline.commit.commit_meeting` and marks a meeting that leaves the source's full upcoming list
with `cancel_missing_meetings`. No adapter inserts into `core.hearings` directly. The live step
is an extra budgeted step of the adapter's existing run, so no cron line changed.
`committee_code` stays `None`; the committee is linked by name through the resolver actions use
(K-510).

## Decision

1. **The source is the legislature's own.** No Open States. Free sources are pre-approved
   (decision 0369). Robots.txt, the Crawl-delay when longer, and the rule 13 User-Agent are
   honored through `PoliteClient`.
2. **Past is not news.** A live step commits a meeting dated in the past silently, so a first
   sight of history never alerts (rule 5). A past meeting keeps its row; it becomes `held` only
   where the source says so.
3. **Backfill commands.** Each adapter with a usable source has
   `python -m kestrel_ingest.adapters.<adapter>.hearings_backfill`, a silent, resumable,
   idempotent backfill from January 2025 (or the earliest session the source still publishes).
4. **Raw first.** Every payload is stored in R2 with its `ingest.raw_objects` row before parsing
   (rule 3). A payload the adapter has already parsed has no second effect (rule 4).
5. **Source keys** use `<source>:hearing:...`, unique to the adapter, so each call to
   `cancel_missing_meetings` touches only its own rows.

### Nebraska (`adapters/ne_legislature`)

- **Source:** the Legislature's own hearing schedule,
  `nebraskalegislature.gov/calendar/hearings_range.php?start=YYYY-MM-DD&end=YYYY-MM-DD`. One
  answer holds every hearing in the window under a date heading; each card prints the committee,
  room, time, and the documents heard, linked as `/bills/view_bill.php?DocumentID=...`
  (`LB77`, `LB467`). The site allows the page at `Crawl-delay: 3`.
- **Live:** one request for today through two days after; a hearing still ahead that leaves the
  list is cancelled by the shared helper.
- **Backfill:** one seven-day window at a time from January 2025, resumable by the next day.
- **Meeting:** Central time, unicameral `ne-legislature`, committee by name, room, status
  (`scheduled`; the source prints no cancellation marker), the day's hearing page as the agenda
  URL, and the heard documents linked by identity (rule 6).
- **Source keys:** `ne-legislature:hearing:<YYYYMMDD>:<HHMM>:<committee-slug>`.
- **Command:** `python -m kestrel_ingest.adapters.ne_legislature.hearings_backfill`

### New Mexico (`adapters/nm_nmlegis`)

- **Source:** the Legislature's session calendar archive,
  `nmlegis.gov/Calendar/Session_Archive?Year=YYYY`. It lists each day's House and Senate schedule
  of committee hearings (`Agendas/Standing/hSchedMMDDYY.pdf` and `sSchedMMDDYY.pdf`). One
  schedule names the committee, date, time, room, and every measure heard. The archive holds the
  2025 session and later; robots.txt disallows only `/*.axd`.
- **Live:** read the current year's archive, then the newest published schedule of each chamber
  (and the three before it). A meeting still ahead that leaves the newest schedule is cancelled.
- **Backfill:** every schedule PDF in the 2025 and later archives, resumable by year and index.
- **Meeting:** Mountain time, chamber from the schedule, committee by name, room, status
  (`scheduled`, or `changed` where the schedule prints a "Revised" marker), the schedule PDF as
  the agenda URL, and the measures linked by identity (rule 6).
- **Source keys:** `nm-nmlegis:hearing:<YYYYMMDD>:<HHMM>:<committee-slug>`.
- **Command:** `python -m kestrel_ingest.adapters.nm_nmlegis.hearings_backfill`

### Wyoming (`adapters/wy_wyoleg`)

- **Source:** the Legislature's own keyless calendar API,
  `api.wyoleg.gov/v2/Calendar/Events/YYYYMMDD`, the same service the wyoleg.gov calendar page
  calls. A committee meeting (`meetingKind` 2) carries the committee, the local start, the room,
  a `revised` flag, and the measures in `sessionMeetingBills` (`HB0008`). Floor sessions,
  conference committees and holidays are other kinds and are not stored as hearings.
- **Live:** one request for today; every committee meeting in the answer is committed. A meeting
  still ahead that leaves the answer is cancelled.
- **Backfill:** one month at a time from January 2025, keeping only the meetings whose start
  falls in that month; resumable by the next month.
- **Meeting:** Mountain time, chamber from `meetingType` (a joint meeting has no chamber and is
  `joint_committee`), committee by name, room, `changed` from `revised`, the agenda document
  when the API carries one, and the measures linked by identity (rule 6).
- **Source keys:** `wy-wyoleg:hearing:<event-id>`.
- **Command:** `python -m kestrel_ingest.adapters.wy_wyoleg.hearings_backfill`

### Vermont (`adapters/vt_legislature`)

- **Source:** the General Assembly's own committee pages. `/committee/list/<site-year>` lists
  every committee; `/committee/loadHistoryByCommittee/<site-year>/?committee=<id>` answers that
  committee's meetings as JSON, with each agenda row's `TimeSlot` and `BillNumber` (`H.2`,
  `S.3`) and any room the comment names. The same service feeds the "Previous Meetings" table on
  each committee page. robots.txt allows both and asks for `Crawl-delay: 30`.
- **Live:** read the committee list and every committee's meetings; the first pass is silent
  (rule 5), later passes commit upcoming meetings live. A meeting still ahead that leaves a
  committee's list is cancelled. A past meeting keeps its row.
- **Backfill:** every committee of the current biennium, resumable by the next committee index.
- **Meeting:** Eastern time, chamber from the committee's name, committee by name (the House or
  Senate prefix and "Committee on" removed), room from the agenda comment, status
  (`scheduled`; the source prints no cancellation marker), the committee's meeting-history page
  as the agenda URL, and the measures linked by identity (rule 6). A meeting whose only time is
  "After Floor" or "-" is skipped because it has no clock time.
- **Source keys:** `vt-legislature:hearing:<site-year>:<meeting-id>`.
- **Command:** `python -m kestrel_ingest.adapters.vt_legislature.hearings_backfill`

### New Hampshire (`adapters/nh_gencourt`)

- **Finding, no adapter code:** the only official committee schedule is the House and Senate
  meeting calendar behind `gc.nh.gov/house/schedule/dailyschedule.aspx` and
  `/senate/schedule/dailyschedule.aspx`. Its data service,
  `CalendarWS.asmx/GetEvents`, answers a SOAP POST with the **current and future** events only:
  on 2026-12-05 it held events from 2026-11-06 to 2027-05-05 and none of the 2025-2026 session's
  committee hearings. It has no date parameter and no archive; the calendars and journals pages
  publish floor calendars, not committee hearing archives. A past-hearings backfill to January
  2025 therefore cannot be built from it, and the feed carries no bill agenda (event details
  pages have a bills grid, but the feed names no bill). A live-only adapter would leave the
  zero-row past problem unchanged, so no adapter is added.
- **To finish later:** if the General Court starts publishing an archive or a dated parameter on
  `GetEvents`, record one session-week answer and add the reader here. The free source is
  pre-approved (decision 0369).
- **Command when built:** `python -m kestrel_ingest.adapters.nh_gencourt.hearings_backfill`

### Rhode Island (`adapters/ri_rilegislature`)

- **Finding, no adapter code:** the official committee calendar at
  `status.rilegislature.gov/legislative_committee_calendar.aspx` lists only upcoming hearings
  (date, committee, time, revised flag, place). It has no year or date parameter; on 2026-12-05 it
  held no rows. The measures on each agenda are in the committee PDFs under
  `rilegislature.gov/Special/comdoc/**/*.pdf` and `/senators/SenateComDocs/**/*.pdf`, and
  robots.txt disallows both (`/Special/comdoc/*.pdf`, `/Special/comdoc/*/*.pdf`,
  `/senators/SenateComDocs/*.pdf`, `/senators/SenateComDocs/*/*.pdf`). The SharePoint `AllItems`
  HTML lists those PDF names and testimony names, but not the meeting time or place, and its
  testimony names are individuals (rule 11). Reading the calendar alone would store hearings with
  no agenda or bills; reading the PDFs would break robots.txt. No adapter is added.
- **To finish later:** if the General Assembly publishes the agenda as HTML or lifts the robots
  rule for the agenda PDFs, record one hearing and add the reader here. The free source is
  pre-approved (decision 0369).
- **Command when built:** `python -m kestrel_ingest.adapters.ri_rilegislature.hearings_backfill`

## Consequence

- Each adapter has a live hearing step inside its existing run and a silent, resumable past
  hearings command. No migration was needed.
- The tests are `services/ingest/tests/test_k515_<state>_hearings.py`.
