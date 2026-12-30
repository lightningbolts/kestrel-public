# 0560: Hearings for New York, Pennsylvania, Illinois, Florida and Georgia

- Task: K-510
- Date: 2026-12-05
- Builds on: 0149 (the fast-adapter checklist), 0150 (the fast-adapter framework), 0253 (the
  federal schedule adapter and `pipeline.commit.commit_meeting`), 0369 (free sources and keys
  pre-approved), 0506 (past hearings in the app)

## Context

`core.hearings` holds zero rows for most legislatures because hearings reach it only from fast
adapters. The owner chose the adapter route on 2026-12-04: each legislature's own official,
free, public schedule, read by its own adapter, never Open States events. This file is the one
decision for the group; each state has its own short section. No migration is needed.

## Decision

- **One engine.** Every state writes standalone meetings through
  `pipeline.commit.commit_meeting`, the same writer the federal schedule uses. A meeting has
  its own source key, chamber, committee, start time in the legislature's zone, location,
  status and agenda items; a bill named on the agenda is linked by the bill identity the
  normalizer already uses. `pipeline.commit` is unchanged. The committee is linked after the
  commit through the existing resolver (`committee_refs.resolve`), because
  `commit_meeting`'s own committee key is govinfo's.
- **Raw first, change only.** Every payload is stored raw before parsing (rule 3). A live
  payload whose bytes did not change is not stored again (rule 4). A backfill run reads no
  events and writes no deliveries (rule 5).
- **Source keys** are `<source>:hearing:...`, unique to the adapter, so
  `cancel_missing_meetings` only touches its own rows. It runs only after the adapter has read
  the source's full list for the window, and only when that list is not empty.
- **Live** runs from each adapter's existing `main`, after its bill run, in the same cron start
  and with the same rule 13 client; no new cron line. The hearing step is its own
  `fast.run_cycle` with its own cursor, because the five bill runners keep their own cursor
  shapes and a hearing failure must not disturb a bill commit. It has its own `fast.is_due`
  check at the adapter's registry pace, so it follows the in-session and idle pacing. Its first
  load is silent (as a backfill) so a first load does not alert on history. A hearing that
  passes keeps its row; only the source saying so makes it `held`, and only a dropped future
  hearing becomes `cancelled`.
- **Backfill.** Each state has
  `python -m kestrel_ingest.adapters.<adapter>.hearings_backfill`, a resumable, idempotent
  backfill from January 2025 (or the earliest stored session, whichever is later). The
  coordinator runs it after merge; it is not run here.

### New York (`ny_nysenate`)

The Assembly's public hearing calendar (`nyassembly.gov/leg/?sh=hear`) and each committee's
hearings page (`nyassembly.gov/comm/?id=<id>&sec=hearings`) are the source. They are free and
keyless. The Senate's Open Legislation agendas need the legislature's key (decision 0045); this
work station has no key, so the Assembly's own notices are read instead. The adapter still
skips its whole run when the key is missing, as before (decision 0045); with the key, the
hearing step reads the Assembly's keyless pages. Notice PDFs are the agenda; New York notices
name no bill, so the subject is the one agenda line. A committee page's video link is the
source saying the hearing was held. Backfill goes to January 2025.

### Pennsylvania (`pa_palegis`)

The House and Senate committee schedules are RSS (`palegis.us/house/rss/committee/schedule`
and the Senate's), and the past meetings are in the archive JSON
(`resources/cfc/committees/archives.cfc`) with a detail page per meeting. The RSS names the
date, time, room, committee and measures; the detail page says "Cancelled." and links the
bills. A past archive meeting the source does not mark cancelled is stored as `held`, because
the archive is the record that it happened. The live RSS carries no detail, so a past RSS
meeting stays `scheduled` and a future one that leaves the feed is cancelled. Backfill goes to
January 2025.

### Illinois (`il_ilga`)

The House and Senate schedule pages (`ilga.gov/House/Schedules`, `/Senate/Schedules`) render the
Today, Week and Month hearing tables in the page; each committee's page
(`/Committees/Hearings/<id>`) keeps its past hearings; a hearing detail page lists the bills
(`DocTypeID=HB&DocNum=1072`) and any cancellation. All are HTML and free. The site disallows
`/api` in robots.txt, so the HTML pages are read, not the `/API/Hearings` endpoint the page's
JavaScript calls. The crawl delay is 10 seconds. Backfill goes to January 2025. The source does
not say a past hearing was held, so a past one stays `scheduled`; a future one that leaves the
upcoming tables is cancelled.

### Florida (`fl_flhouse`)

The House publishes a schedule for any date at
`flhouse.gov/Sections/HouseSchedule/houseschedule.aspx?date=MM-DD-YYYY`, and a final meeting
notice at `/Sections/Committees/meetingnotice.aspx?MeetingId=<id>`; the notice names each bill
and its title. The Senate publishes each committee's meeting records at
`flsenate.gov/Committees/Show/<code>/<year>`, and the official notice PDF at
`/Committees/Show/<code>/MeetingNotice/<id>`; the PDF names the bills on the agenda. Both are
free, public and keyless. The House live step reads today through two weeks; the Senate live
step reads each current-term committee's page. A meeting that leaves the upcoming list is
cancelled; a past one is left alone. Backfill goes to January 2025.

### Georgia (`ga_legis`)

The General Assembly's own API answers `GET /api/meetings?startDate=YYYY-MM-DD&endDate=...` with
every committee meeting in the range: an id, start, subject, location, chamber and an agenda
PDF. It is the same free, keyless service the site's Angular app reads (`api.py`). The agenda
PDF names the bills. The live step reads today through 60 days; the backfill reads one month at
a time from January 2025. A meeting that leaves the upcoming list is cancelled; a past one is
left alone. `tests/fast/ga_fake.py` answers the meetings endpoint with an empty list so the
existing Georgia tests keep their run shapes.

## Consequence

- The hearings page and a bill page now show these states' meetings as they are published.
- A new state or a changed source shape is a logged error for that payload, never a guess.
- This file grows a short section per state in the K-510 work order.
