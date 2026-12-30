# 0561 Hearings for Michigan, North Carolina, Virginia, New Jersey and Minnesota

- Date: 2026-12-05
- Task: K-511
- Builds on: decisions 0149, 0150, 0253, 0461, 0506, 0522

## Context

`core.hearings` held no rows for most legislatures. Hearings reached it only from fast adapters,
and Open States events are not read. The owner chose the adapter route: each legislature's own
official, free schedule, read by its own adapter. This task covers five states in one group, a
short section each, with no migration.

The shared meeting writer (`pipeline.commit.commit_meeting` and `cancel_missing_meetings`) is the
one the federal schedules adapter uses: a standalone meeting, its agenda, events only on a live
run, and a meeting still ahead that leaves the source's full list marked cancelled. Every state
here goes through it, so none inserts into `core.hearings` directly. The live step is an extra
budgeted step of the adapter's existing run, after its bills, so no cron line changed.

## Decision

1. **The meeting source is the legislature's own.** No Open States, no scraper. Free sources are
   pre-approved (decision 0369). Robots.txt, the Crawl-delay when longer, and the rule 13
   User-Agent are honored through `PoliteClient`.
2. **A committee key can name its own source.** `_meeting_committee` keyed every committee
   `govinfo/<code>` because only Congress used it. A state's adapter now sets
   `committee_source_key`, and `_meeting_committee` uses it when present, else keeps
   `govinfo/<code>`. The change is additive: the federal adapter is unchanged (decision 0561,
   the only change to `pipeline/commit.py`).
3. **Backfill commands.** Each adapter has
   `python -m kestrel_ingest.adapters.<adapter>.hearings_backfill`. Each is a backfill run: no
   events and no deliveries (rule 5), resumable through its own cursor, idempotent (rule 4).
4. **Raw first.** Each calendar, meeting page, schedule response and docket is stored in R2 with
   its `ingest.raw_objects` row before parsing (rule 3).
5. **Past is not news.** A live step commits a meeting dated in the past as a silent backfill
   row even when the run is live, so a first sight of history never alerts. A past row keeps its
   status unless the source says "Cancelled" or "Ended".

### Michigan (`adapters/mi_legislature`)

- **Source:** `legislature.mi.gov/Committees/Meetings?sortBy=CalendarTime`, the committee meeting
  RSS feed `.../RssFeeds/comschedule.xml`, and one page per meeting
  `/Committees/Meeting?meetingID=<id>`. The site's Automated Data Collection Policy allows one
  request a second; it has no robots.txt.
- **Live:** one calendar read, then a meeting page for each row the calendar marks new or
  updated and each feed item; at most 40 meeting pages a run. A meeting that leaves the calendar
  ahead of time is cancelled.
- **Backfill:** meeting ids are sequential. The runner walks from `FIRST_ID` 4716 (the first page
  still published for January 2025) to the newest id the calendar names. It reads the pages that
  exist and skips the 400s. January 2025 onward.
- **Meeting:** chamber from the committee link (`house.mi.gov`/`senate.michigan.gov`), date and
  time from the page, `Cancelled` from the date row, room from `Location`, agenda bills from the
  `/Search/ExecuteSearch?...number=` links. Past meetings stay `scheduled`: the source prints no
  "held".
- **Command:** `python -m kestrel_ingest.adapters.mi_legislature.hearings_backfill`

### North Carolina (`adapters/nc_ncleg`)

- **Source:** `www.ncleg.gov/LegislativeCalendar/` (current) and
  `/LegislativeCalendar/<month>/<year>` (every month back to 2006). robots.txt allows the reads
  at a `Crawl-delay` of 2.
- **Live:** one current calendar read. Each row says the day, time, chamber, committee, room,
  `CANCELLED`/`UPDATED` in the committee name, an `Ended` badge, a notice document, and the
  bills on the agenda as `/BillLookUp/<year>/<H|S><n>`.
- **Backfill:** one request a month from January 2025, resumable by month.
- **Bill type:** the calendar prints `H2`/`S13`, not `HB 2`/`SB 13`. The number is unique in its
  chamber, so the adapter reads the stored bill's real type from `core.bills` before the commit;
  a number Kestrel does not hold stays a loose line with its printed text.
- **Status:** `CANCELLED` is cancelled, an `Ended` badge is held, `UPDATED` without `Ended` is
  changed, else scheduled.
- **Command:** `python -m kestrel_ingest.adapters.nc_ncleg.hearings_backfill`

### Virginia (`adapters/va_lis`)

- **Source:** the LIS public schedule API the site's own JavaScript calls,
  `lis.virginia.gov/Schedule/api/GetScheduleListAsync?startDate=&endDate=`, and one docket
  `Calendar/api/GetDocketsByIdAsync?docketId=`. The `WebAPIKey` request header is the public
  constant in `main.*.chunk.js`, not a secret. This is an undocumented legislature API: every
  response is shape-checked and a bad one raises `ShapeChanged` (decision 0149 section 1 rule 9).
- **Meetings:** `Committee` rows are meetings; `Docket` rows are the same kind of meeting with a
  docket. Both carry the committee number, date, printed time, room, cancellation and comments.
  A docket's categories and bills become the hearing's items (`HB32` -> `HB 32`).
- **Live:** a 62-day window, then one docket read for each meeting whose schedule version moved.
  A meeting that leaves the window ahead of time is cancelled. A past meeting keeps its row.
- **Backfill:** weekly windows from January 2025; the API itself still carries 2022 onward.
- **Command:** `python -m kestrel_ingest.adapters.va_lis.hearings_backfill`

### New Jersey (`adapters/nj_njleg`)

- **Source:** `www.njleg.state.nj.us/api/schedules/house/A` and `/house/S`, the public schedule
  API behind the committee pages. Each answer is the current Legislature's whole schedule with
  the committee, date, start time, room, status and the chair's posted text. The public agenda
  endpoint answers only while a meeting is live, so the posted text is the record Kestrel reads;
  its bill citations (`A4070`, `S5032`) become the items.
- **Limitation recorded:** the API serves the current Legislature (2026-2027) only. Its 2025
  Legislature schedule is not published through it, and the 2024 archive has no schedule feed.
  The backfill therefore starts at the current Legislature, the earliest session the source still
  publishes; January 2025 is not available from this source.
- **Live:** both lists, then a commit only of the rows whose fields moved. A meeting that leaves
  the list ahead of time is cancelled.
- **Backfill:** both lists once, resumable chamber by chamber.
- **Command:** `python -m kestrel_ingest.adapters.nj_njleg.hearings_backfill`

### Minnesota (`adapters/mn_legislature`)

- **Source, Senate:** `mnsenate.gov/api/schedule/upcoming`, `/allDates` and
  `/daily?date=<date>`. `/allDates` goes back to 2015; each daily answer gives the committee,
  room, revision history and agenda text with `SF 123`/`HF 456` citations.
- **Source, House:** `house.mn.gov/Schedules/All`, the currently posted meetings. The dated
  pages (`/Schedules/<mmddyyyy>`) keep floor sessions but not past committee meetings, so the
  House publishes no archive of past committee meetings. The backfill reads the Senate history
  and the House's current list; this limitation is recorded here.
- **Live:** the Senate upcoming list and the House current list, then a commit only of the rows
  whose fields moved.
- **Backfill:** Senate day by day from January 2025, resumable by day, plus the House's current
  list once.
- **Command:** `python -m kestrel_ingest.adapters.mn_legislature.hearings_backfill`

## Consequence

- Each adapter has a live hearing step inside its existing run and a silent, resumable past
  hearings command. No cron line changed and no migration was needed.
- Michigan, North Carolina, Virginia and Minnesota's Senate carry hearings from January 2025.
  New Jersey starts at January 2026 because its schedule API publishes only the current
  Legislature; Minnesota's House starts at its current posted list because the House keeps no
  past committee archive. Those two findings are part of this decision, not silent gaps.
- `core.hearings` rows from these adapters use source keys `mi-legislature:meeting:<id>`,
  `nc-ncleg:calendar:<notice>`, `va-lis:schedule:<id>`, `nj-njleg:meeting:<code>:<date>` and
  `mn-legislature:senate:<id>` / `mn-legislature:house:<date>:<committee>`, so each
  adapter's `cancel_missing_meetings` touches only its own rows.
- The tests are `services/ingest/tests/test_k511_{mi,nc,va,nj,mn}_hearings.py`; each parses its
  recorded fixture, writes a live meeting and its agenda, repeats the payload with no new event,
  runs and resumes a silent backfill, and cancels a dropped meeting without touching a past one.

## Committees a roster does not hold (added in review)

A state meeting links to its committee by name through the resolver actions use. When no roster
row fits (Florida's House subcommittees, interim or select committees, a schedule's own wording),
`commit_meeting` keeps that committee once under `<source>/committee/<chamber or joint>/<name key>`
and links the hearing to it, so every hearing that names a committee has a committee page. This
is K-422's keyed-row pattern: `pipeline.committee_dedupe` folds such a row into a roster row whose
name fits once the roster has one. Only Congress keys committees by code (`govinfo/`).
