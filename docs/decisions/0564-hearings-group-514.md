# 0564: Hearings for Alaska, Arkansas, Delaware, Hawaii, Idaho and Maine

- Task: K-514
- Date: 2026-12-05
- Builds on: 0149 (the fast-adapter checklist), 0150 (the fast-adapter framework), 0253 (the
  federal schedule adapter and `pipeline.commit.commit_meeting`), 0369 (free sources and keys
  pre-approved), 0506 (past hearings in the app), 0560 (the K-510 hearings group), 0561 and
  0562 (the K-511 and K-512 hearings groups)

## Context

`core.hearings` holds zero rows for 38 of 54 legislatures because hearings reach it only from
fast adapters. The owner chose the adapter route on 2026-12-04: each legislature's own official,
free, public schedule, read by its own adapter, never Open States events. This file is the one
decision for the group; each state has its own short section. No migration is needed.

## Decision

- **One engine.** Every state writes standalone meetings through
  `pipeline.commit.commit_meeting`, the same writer the federal schedule and K-510 to K-512 use.
  A meeting has its own source key, chamber, committee, start time in the legislature's zone,
  location, status and agenda items; a bill named on the agenda is linked by bill identity.
  `pipeline.commit` is unchanged.
- **Raw first, change only.** Every payload is stored raw before parsing (rule 3). A payload
  whose bytes did not change is not stored again (rule 4). A backfill run reads no events and
  writes no deliveries (rule 5).
- **Source keys** are `<source>:hearing:...`, unique to the adapter. `cancel_missing_meetings`
  runs only after the adapter has read the source's full list for the window and only on a live
  run; a backfill never cancels.
- **Live** runs from each adapter's existing `main`, after its bill run, in the same cron start
  and with the same rule 13 client; no new cron line. The hearing step is its own
  `fast.run_cycle` with its own cursor, and it uses the adapter's registry pace through
  `fast.is_due`. Its first load is silent (as a backfill), so a first load does not alert on
  history. A hearing that passes keeps its row; only the source saying so makes it `held`, and
  only a dropped future hearing becomes `cancelled`.
- **Backfill.** Each state has
  `python -m kestrel_ingest.adapters.<adapter>.hearings_backfill`, a resumable, idempotent
  backfill from January 2025 (or the earliest stored session, whichever is later). The
  coordinator runs it after merge; it is not run here.

### Alaska (`ak_basis`)

The Legislature's BASIS public service API (`www.akleg.gov/publicservice/basis`, the same keyless
API the bill adapter reads, decision 0240) answers the `committees` section with every committee;
the `Meetings;startdate=<day>;enddate=<day>;details` include adds the meetings in a date range and
their agenda slices. Each meeting gives its day, start time in Juneau, committee, sponsor code,
chamber, location, `MeetingCanceled`/`MeetingPostponed`, the notice's change text and the meeting
page URL; a slice names a measure in `BillRoot` ('HB  10'). A joint committee is posted once for
each chamber with one id; both rows become one meeting keyed by committee and start. The slices'
prose can name staff and presenters, so only the measures are kept (rule 11). A meeting whose
minutes are posted is `held`; a canceled or postponed one is `cancelled`; a rescheduled, delayed
or moved one is `changed`. The live step reads two weeks behind and four months ahead and cancels
a future meeting that leaves that list. The backfill reads one month at a time back to January
2025, saving its cursor after each month.

### Arkansas (`ar_arkleg`)

The General Assembly's meeting calendar
(`arkleg.state.ar.us/Calendars/Meetings?meetingStartDate=<day>&meetingEndDate=<day>`) lists a date
range's meetings: a day heading, then each meeting's time, committee, room and a link to the
official agenda PDF. The PDF names the measures and the room; its prose also names members and
presenters, so only the bill numbers are stored (rule 11). The live step reads two weeks behind
and four months ahead and cancels a future meeting that leaves that list. The backfill walks the
same calendar one week at a time from January 2025 and saves its cursor after each week. A past
meeting is `held`; a `Meeting Cancelled` row is `cancelled`, and an agenda that says it was
revised, or a row marked rescheduled or moved, is `changed`.

### Hawaii (`hi_capitol`)

The Legislature's own site on `data.capitol.hawaii.gov` (the host the bill adapter reads,
decision 0173) has two pages. `session/upcominghearingsfiltered.aspx` is the live list: date and
start time, committee code, room, chamber and a link to the official notice.
`sessions/session<year>/hearingnotices/` is the archive: every notice file the Legislature still
publishes, back through the session. Each notice names its committee, date, time, place, chamber
and the measures on its agenda; its prose also names the members and presenters, so only the
committee, place and bill numbers are stored (rule 11). A notice's file name carries the
committee code and the date, which is the source key with the notice's start minute. The live
step reads the upcoming list and cancels a future hearing that leaves it. The backfill walks the
archive from January 2025 one notice at a time, saving its cursor. A past notice is `held`; a
`DEFER` or `CANCELLED` notice is `cancelled`, and a revised notice `changed`. A bill (`HB`/`SB`)
links in its term session (`2025-2026`); a resolution, which the term state numbers by year, is
stored as a line without a bill link, the same split decision 0389 records for Hawaii's bills.

### Maine (`me_legislature`)

The Calendar SPA (`legislature.maine.gov/Calendar/`) reads a keyless Breeze/OData service at
`/backend/breeze/data`. `getCalendarEventsRawByDayLocation` (with `OnlyPHWS=true`) returns the
public hearings and work sessions of a date range: event id, type (`PH` or `WS`), start and end
time, room, host committee, and whether it was cancelled or postponed. `getCalendarEventsBills`
returns each event's measures as LD and paper numbers. The service also sends a contact name,
which is a person and is never stored (rule 11). A joint hearing appears once per participating
committee under one event id; the host committee names the meeting and the id is the source key.
The service names no chamber, so a Maine meeting is stored as a joint committee. The live step
reads two weeks behind and four months ahead; the backfill walks one month at a time from January
2025, saving its cursor. A past meeting is `held`; a cancelled or postponed one is `cancelled`.
Bills link as `LD` in the Legislature the meeting belongs to (the 132nd for 2025-2026).

### Delaware (`de_legis`)

The General Assembly's own site renders its meeting lists with Kendo grids that read keyless JSON
endpoints with one empty form POST. `/json/CommitteeMeetings/GetUpcomingCommitteeMeetings` is the
upcoming list (meeting id, date and time, committee, room, status id, revision marker);
`/json/MeetingMinutes/GetAllCommitteesWithMeetingMinutes?assemblyId=<id>` lists each committee
that posted minutes in a General Assembly; `GetCommitteeMeetingMinutes?committeeId=<id>` lists
that committee's meetings with their minutes and `MeetingDateTime`;
`GetCommitteeMeetingItems?committeeMeetingId=<id>` gives the agenda, each item's
`LegislationDisplayCode` ('HB 6'). The notice page (`/MeetingNotice?committeeMeetingId=<id>`) is
the agenda URL. The meeting id is the source key, so a meeting seen in the upcoming list and later
in the minutes is one row. The live step reads the upcoming list and cancels a future meeting
that leaves it; the list is empty out of session, which is an empty result, not an error. The
backfill walks the committees with minutes in the 153rd and 154th General Assemblies from January
2025, one committee at a time, saving its cursor. A meeting read from its minutes is `held`; the
grid's status 2 is `cancelled`, and a revision marker makes it `changed`. The service sends bill
titles and chair names; only the bill number and committee are stored (rule 11).

### Idaho (`id_legislature`)

The Legislature publishes each standing committee's agendas as PDFs under
`legislature.idaho.gov/sessioninfo/<year>/standingcommittees/`. The session's
`standingcommittees/` page lists the committees; each committee page lists every meeting of the
session with an `-Agenda.pdf` (and a `-Minutes.pdf`), the file name carrying the date and usually
the start time (`260115_hjud_0130PM-Agenda.pdf`). The agenda PDF names the committee, room, date,
time and the measures before it ('H 525', 'HCR 23'). The pages are allowed by robots.txt;
`/sessioninfo/` is not disallowed, while the committee calendar's `action~` views are, so those
are not read. The live step reads the current session's committee pages and commits the meetings
in a window around today; the backfill walks 2025 and 2026 one agenda at a time, saving its
cursor. The meeting key is the committee code, the day and the start minute. A `mtg_cancel` file
is `cancelled`, an `AMENDED` agenda `changed`, and a past agenda `held`. The PDFs name the
members and presenters, so only the bill numbers and the meeting's own fields are stored (rule
11). Bills link by their `H`/`S` number in the meeting's year session.
