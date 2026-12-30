# 0563 Hearings for Iowa, Kansas, Oklahoma, Connecticut, Indiana and Mississippi

- Date: 2026-12-05
- Task: K-513
- Builds on: decisions 0149, 0150, 0162, 0461, 0506, 0522

## Context

`core.hearings` held zero rows for 38 of 54 legislatures because hearings reach it only from fast
adapters; Open States events are never scraped or normalized. The owner chose the adapter route:
each legislature's own official, free, public source, read by its own adapter (decision 0563 is
the K-513 work order). This task covers six states in one group, a short section each, with no
migration.

Decision 0162 assumed Iowa's hearings came through Open States. They never did: the Open States
Iowa scraper stores no event for a committee meeting, so the assumption is corrected here. The
same is true for the other five states.

Every state writes standalone meetings through `pipeline.commit.commit_meeting` and marks a
meeting that leaves the source's full upcoming list with `cancel_missing_meetings`. No adapter
inserts into `core.hearings` directly. The live step is an extra budgeted step of the adapter's
existing run, so no cron line changed. `committee_code` stays `None`; the committee is linked by
name through the resolver actions use (K-510).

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
   Indiana and Mississippi have no adapter, for the reasons in their sections.
4. **Raw first.** Every payload is stored in R2 with its `ingest.raw_objects` row before parsing
   (rule 3). A payload the adapter has already parsed has no second effect (rule 4).
5. **Source keys** use `<source>:hearing:...`, unique to the adapter, so each call to
   `cancel_missing_meetings` touches only its own rows.

### Iowa (`adapters/ia_legis`)

- **Source:** `legis.iowa.gov/committees/meetings/meetingsListChamber?chamber=H|S&reqType=S&bDate=MM/DD/YYYY&eDate=MM/DD/YYYY`.
  One answer holds every meeting in the window: standing committees, appropriations
  subcommittees, subcommittees on bills, and council/interim/public hearings. Each row prints the
  date and time, committee, room and agenda; the bills the agenda names are BillBook links
  (`HSB 4`, `HF 446`). A cancelled row carries `cancelledMeeting`; a rescheduled agenda is
  `changed`. robots.txt disallows only `/chambers/`.
- **Live:** one request per chamber for today through 14 days; a meeting still ahead that leaves
  the list is cancelled.
- **Backfill:** one window a month per chamber from January 2025, resumable by month.
- **Meeting:** Central time, chamber from the list, committee by name, room, status, agenda bills
  linked by identity. A past meeting stays `scheduled`: the source prints no "held".
- **Source keys:** `ia-legis:hearing:<chamber>:<group>:<YYYYMMDD>:<HHMM>`.
- **Command:** `python -m kestrel_ingest.adapters.ia_legis.hearings_backfill`

### Kansas (`adapters/ks_kslegislature`)

- **Source:** the KLISS API's `api/v1/hearings/?biennium=<biennium>`, newest first, pages of 500.
  Each row is one bill on an agenda with the committee (`committee_kpid`, `committee_title`),
  chamber, legislative date, printed time, room, status (`scheduled` or `canceled`) and measure
  numbers. It is the same keyless, free service the rest of the Kansas adapter reads. The page's
  HTML twin is behind a Cloudflare challenge, so the API is the source read.
- **Live:** the current biennium, from the newest row back past seven days. That covers every
  meeting still ahead; a meeting still ahead that leaves the list is cancelled.
- **Backfill:** every page of every biennium from `b2025_26` to the current one, resumable by
  biennium and offset.
- **Meeting:** one committee, date and time; its rows' bills become the agenda. The API prints a
  bogus `Z` on `hearing_datetime`, so the clock is read in Central (as decision 0166). A meeting
  is cancelled only when every row is; one cancelled bill does not cancel the meeting. A row with
  no committee is skipped.
- **Source keys:** `ks-kslegislature:hearing:<committee_kpid>:<YYYYMMDD>:<HHMM>`.
- **Command:** `python -m kestrel_ingest.adapters.ks_kslegislature.hearings_backfill`

### Oklahoma (`adapters/ok_okhouse`)

- **Source, House:** the House's own calendar API, `www.okhouse.gov/api/events`, a POST of
  `start`, `end`, `sort`, `offset` and `limit` that answers every committee meeting in the window
  with its committee, UTC start, room, `isCancelled`, agenda item text, and the meeting-notice
  link. It is the keyless service the site's own JavaScript reads. The service answers a
  `text/plain` body; a JSON content type is a server error, so the adapter posts the body as
  plain text. This is a source quirk, not a secret.
- **Source, Senate:** `oksenate.gov` answers a Sucuri JavaScript challenge to a non-browser
  client. The House's API carries House and joint meetings only, so the Senate's meetings are not
  read. That is a recorded limitation of this adapter, not a silent gap.
- **Live:** today back one day through 30 days ahead, at most every 15 minutes (the API's agenda
  payload is large, so the hearing step is budgeted). A meeting still ahead that leaves the list
  is cancelled.
- **Backfill:** one month at a time from January 2025, resumable by month.
- **Meeting:** Central time from the UTC `startDatetime`, chamber `ok-lower`, committee by name,
  room, cancelled from `isCancelled`, agenda bills parsed from the item text (`HB 3329`,
  `HJR 1019`), notice PDF as the agenda URL. The PDF itself is not fetched, so no individual's
  name from an agenda is stored (rule 11).
- **Source keys:** `ok-okhouse:hearing:<customId>`.
- **Command:** `python -m kestrel_ingest.adapters.ok_okhouse.hearings_backfill`

### Connecticut (`adapters/ct_cga`)

- **Source:** the General Assembly's Legislative Bulletin, one PDF per session day at
  `cga.ct.gov/<year>/bul/pdf/<year>BUL<MMM><DD>-R00-BUL.pdf` (the suffix is the month padded
  to three digits and the day to two: `2026BUL00304`), listed at
  `cga.ct.gov/asp/menu/Clerkdoclist.asp?house=X&doc_type=bul`. Its `COMMITTEE MEETINGS` section
  prints each committee, date, time and room, with a leading `*` for a change; the `PUBLIC
  HEARINGS` section prints the hearing and a `SUBJECT MATTER` list of the measures (`S.B. No. 7`,
  `H.B. No. 5002`). The PDF paths are allowed by robots.txt; the pages under `/html/` are not
  read.
- **Live:** read the list; fetch the newest bulletin only when its URL moved. A meeting still
  ahead inside the bulletin's printed horizon that leaves the list is cancelled; a stored meeting
  beyond that horizon is not listed yet and is left alone.
- **Backfill:** walk the weekdays from January 2025, a 404 is a day without a bulletin, resumable
  by weekday. It is the heaviest backfill in this group (about 900 KB a session day) and is the
  coordinator's to run.
- **Meeting:** Eastern time, joint committee (`kind='joint_committee'`, no chamber; an
  Appropriations subcommittee work session is `work_session`), committee by name, room, `changed`
  from the `*` marker, bills from `SUBJECT MATTER`. A hearing that starts "immediately following"
  another is skipped because the named hearing is the row.
- **Source keys:** `ct-cga:hearing:<committee>:<YYYYMMDD>:<HHMM>[:<subcommittee>]`.
- **Command:** `python -m kestrel_ingest.adapters.ct_cga.hearings_backfill`

### Indiana (`adapters/in_iga`)

- **Finding, no adapter code:** the IGA API's `/{session}/meetings` and `/{session}/calendars`
  resources are the only official meeting source, and every call (robots.txt included) answers
  403 without the legislature-issued `INDIANA_API_KEY` (decision 0163; the API's shape for
  meetings was already unverified). This work station has no key, so no fixture could be
  recorded from the real source, and a parser written against a guessed shape would break rules
  10 and 14 and decision 0149's no-guess rule. The existing adapter still skips Indiana when the
  key is missing, as before.
- **To finish later:** with `INDIANA_API_KEY` in the environment, record one `/{session}/meetings`
  response (and one day's meeting detail if the listing links to it), then add the reader and
  `hearings_backfill` here. The free key is pre-approved (decision 0369); it must go in the
  GitHub `production` secret, never the repo.
- **Command when built:** `python -m kestrel_ingest.adapters.in_iga.hearings_backfill`

### Mississippi (`adapters/ms_billstatus`)

- **Finding, no adapter code:** `legislature.ms.gov/legislators/house-standing-meetings/` and
  `/senate-standing-meetings/` load `billstatus.ls.state.ms.us/<session>/pdf/h_standing.pdf` and
  `s_standing.pdf`. These are a **weekly pattern** of reserved times ("Tuesday 9:00, Room 202,
  Agriculture"), not dated meetings: the page says the chairman may or may not schedule a
  meeting and points to a "daily Committee Meeting Schedule" that the site does not publish as a
  file or page. The Reports & Schedules page lists only the same standing PDFs; the Daily Actions
  reports list bill actions, not meetings. Storing the weekly pattern as if it were dated
  meetings would be mock data (rule 10).
- **To finish later:** if the House or Senate starts publishing its daily committee meeting
  schedule, record one day and add the reader here; the standing PDF alone is not a source of
  dated hearings.
- **Command when built:** `python -m kestrel_ingest.adapters.ms_billstatus.hearings_backfill`

## Consequence

- Each adapter has a live hearing step inside its existing run and a silent, resumable past
  hearings command. No migration was needed.
- Decision 0162's assumption that Iowa hearings arrived through Open States is corrected: this
  adapter is the source, and the list goes back to January 2025.
- The tests are `services/ingest/tests/test_k513_{ia,ks,ok,ct}_hearings.py`; each parses its
  recorded fixture, writes a live meeting and its agenda, repeats the payload with no new event,
  runs and resumes a silent backfill, and cancels a dropped meeting without touching a past one.
  Indiana and Mississippi have no test because they have no adapter.
