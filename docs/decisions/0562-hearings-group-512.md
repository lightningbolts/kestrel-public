# 0562: Hearings for Missouri, Wisconsin, Colorado, Kentucky, Louisiana and South Carolina

- Task: K-512
- Date: 2026-12-05
- Builds on: 0149 (the fast-adapter checklist), 0150 (the fast-adapter framework), 0253 (the
  federal schedule adapter and `pipeline.commit.commit_meeting`), 0369 (free sources and keys
  pre-approved), 0506 (past hearings in the app), 0560 (the K-510 hearings group)

## Context

`core.hearings` holds zero rows for 38 of 54 legislatures because hearings reach it only from
fast adapters. The owner chose the adapter route on 2026-12-04: each legislature's own official,
free, public schedule, read by its own adapter, never Open States events. This file is the one
decision for the group; each state has its own short section. No migration is needed.

## Decision

- **One engine.** Every state writes standalone meetings through
  `pipeline.commit.commit_meeting`, the same writer the federal schedule and K-510 use. A meeting
  has its own source key, chamber, committee, start time in the legislature's zone, location,
  status and agenda items; a bill named on the agenda is linked by bill identity. `pipeline.commit`
  is unchanged.
- **Raw first, change only.** Every payload is stored raw before parsing (rule 3). A live payload
  whose bytes did not change is not stored again (rule 4). A backfill run reads no events and
  writes no deliveries (rule 5).
- **Source keys** are `<source>:hearing:...`, unique to the adapter. `cancel_missing_meetings`
  runs only after the adapter has read the source's full list for the window, and only on a live
  run; a backfill never cancels.
- **Live** runs from each adapter's existing `main`, after its bill run, in the same cron start
  and with the same rule 13 client; no new cron line. The hearing step is its own
  `fast.run_cycle` with its own cursor, and it uses the adapter's registry pace through
  `fast.is_due`. Its first load is silent (as a backfill) so a first load does not alert on
  history. A hearing that passes keeps its row; only the source saying so makes it `held`, and
  only a dropped future hearing becomes `cancelled`.
- **Backfill.** Each state has
  `python -m kestrel_ingest.adapters.<adapter>.hearings_backfill`, a resumable, idempotent
  backfill from January 2025 (or the earliest stored session, whichever is later). The
  coordinator runs it after merge; it is not run here.

### Wisconsin (`wi_legis`)

The Legislature's committee schedule (`committeeschedule.legis.wisconsin.gov`) has a print view
for any week, the same page the live bill runner already reads for today's meetings. It gives
every meeting's committee, kind, time, room, `REVISED:`/`CANCELED:` notice and the proposals on
its agenda; it goes back through the whole biennium, so the backfill walks week by week from
January 2025. The live step reads the current week and the next five. A meeting's source key
includes its week, so `cancel_missing_meetings` touches only the week just read, and no request
for an older week is needed. The source does not say a past meeting was held, so a past meeting
keeps its published status.

### Missouri (`mo_legislature`)

The House publishes the hearings still ahead in `documents.house.mo.gov/xml/<code>-
UpcomingHearingList.XML` (committee, room, date, time, the notice's own id and status, and a
`HearingBill` row when the agenda names a measure). The Senate publishes the same in
`www.senate.mo.gov/HearingsSchedule/hrings.htm` (committee, date, time, room, agenda text and an
`Amended` marker). Both are free and keyless; the House host asks for a 20 second crawl delay,
which `PoliteClient` honors. A meeting both chambers list is one row, keyed by committee and
start. **Neither chamber keeps a past hearing schedule**: `AllHearings.aspx` and `hrings.htm` are
the list still ahead, and a hearing leaves the page after its day. The live step stores the
upcoming meetings and cancels one dropped before its day. The backfill reads the same two pages
once, silently, from January 2025, so Missouri history starts at the merge date; this is the
limit the source sets, and it is recorded here rather than invented around.

### Colorado (`co_leg`)

The General Assembly has no API. Its Schedule page (`leg.colorado.gov/schedule`) gives every
upcoming committee meeting with day, time, room, committee and an agenda link
(`/agenda/committee/<id>`); the agenda page names the measures. That is the live source. Each
committee page (`/committees/<session>/<kind>/<slug>`) has a "Committee Activity" menu of every
meeting it still lists, and each meeting's staff summary
(`/committee_meeting_summary/<id>`) gives the date, start time, room, committee and hearing
items with their measures. That is the backfill, back to January 2025. The summary's prose names
staff and members; only the measures are stored (rule 11). A summary page is the record that a
meeting happened, so a past meeting from it is `held`; the live schedule says `scheduled`,
`changed` or `cancelled`. Both sources key a meeting by committee and start minute, so a meeting
first seen live and later in the backfill is one row.

### Kentucky (`ky_lrc`)

The Legislative Calendar (`apps.legislature.ky.gov/legislativecalendar`) gives the coming week's
meetings with day, time, room, committee and agenda text. Each committee's Meeting Materials page
(`apps.legislature.ky.gov/CommitteeDocuments/<id>`) keeps every meeting back through prior years
with the agenda PDF, which names the measures and the room; the backfill walks the House and
Senate standing, interim joint, special and statutory committee lists, each committee's detail
page and its materials page. The calendar's agenda text names the people presenting; only bill
citations are stored (rule 11). A materials page is the record that a past meeting happened, so
a past meeting from it is `held`; the live calendar's status is `scheduled`, `changed` or
`cancelled`. The live step reads the one calendar page and cancels a meeting dropped from its
week. The backfill goes to January 2025.

### Louisiana (`la_legis`)

The Legislature's own Scheduled Meetings page (`legis.la.gov/legis/ByCmte.aspx`) lists the House,
Senate and joint committee meetings still ahead, with date, time, room, status and an agenda link
(`Agenda.aspx?m=<id>`); the agenda page gives the committee, date, time, room, status and the
business lines. Both are free, public and keyless, and the agenda text names people who present,
so only the measures are stored (rule 11). **The source keeps no past-meeting list**: the House's
weekly schedule is the same list, and the agendas directory has no index. The live step stores
the upcoming meetings and cancels one dropped before its day; the backfill reads the same page
once, silently. Louisiana history starts at the merge date, as the source requires.

### South Carolina (`sc_statehouse`)

The Legislative Services Agency's meeting schedule (`www.scstatehouse.gov/meetings.php?chamber=H`
and `?chamber=S`) gives each week's committee meetings with the time, room, committee and a
link to the official agenda PDF (`/agendas/126h16284.pdf`); `archiveweek` walks back (`1` is last
week) and `-1` is next week, all the way to 2024. Only a row with an agenda PDF counts as a
hearing: the page is also a room-booking list, and its other rows name people ("Legislative
Group: Rep. ..."), which rule 11 keeps out of a table. The agenda PDF names the measures, which
are linked by bill identity. The live step reads two weeks ahead, the current week and the week
behind; the backfill walks `archiveweek` back to January 2025, eight weeks a run. Source keys
carry their week, so cancellation touches only the week just read.

## Consequence

- The hearings page and a bill page gain these states' meetings as the sources publish them.
- A changed source shape is a logged error for that payload, never a guess.
- A state whose official source keeps no past schedule gets history only from the merge forward;
  Missouri is such a state, and its section says so.
