# 0566: Hearings for Tennessee, West Virginia and DC

- Task: K-516
- Date: 2026-12-05
- Builds on: 0045 (the LIMS key and its robots.txt), 0149 (the fast-adapter checklist), 0150
  (the fast-adapter framework), 0253 (`pipeline.commit.commit_meeting`), 0369 (free sources are
  pre-approved), 0506 (past hearings), 0560 to 0564 (the K-510 to K-514 hearings groups)

## Context

`core.hearings` holds zero rows for 38 of 54 legislatures because hearings reach it only from
fast adapters; Open States events are never scraped or normalized. The owner chose the adapter
route on 2026-12-04: each legislature's own official, free, public schedule, read by its own
adapter, never Open States events. This task covers Tennessee, West Virginia and DC, which have
no fast bill adapter: their bills come through Open States, so each new adapter is a hearings-only
fast adapter (`primary=False`) and never becomes the bill source.

Every meeting is written through `pipeline.commit.commit_meeting`; `committee_code` stays `None`
and the committee is linked by name with the same resolver actions use (K-510). No adapter inserts
into `core.hearings` or `core.hearing_items`; `pipeline.commit` is unchanged. Every payload is
stored raw before parsing (rule 3), a payload whose bytes did not change is not stored again
(rule 4), and a backfill writes no event and no delivery (rule 5). Source keys are
`<source>:hearing:...`, unique to each adapter, so `cancel_missing_meetings` touches only its own
rows and runs only after the adapter has read the source's full list for the window.

## Tennessee: no adapter, because robots.txt forbids reading the source

The General Assembly publishes its committee calendars on `capitol.tn.gov` and
`wapp.capitol.tn.gov`. On 2026-12-05 both hosts answered `robots.txt` with:

```
User-agent: *
Disallow: /
```

The only other official host checked, `www.tn.gov`, answers 403 to the Kestrel client. Reading
the calendars would break rule 12 (respect `robots.txt`), and no other official Tennessee
hearing source was found whose terms allow us. Tennessee therefore has no adapter, fixtures,
registry entry, freshness row or cron line. This is the task's acceptable "the source forbids
reading it" result, and it is recorded here rather than worked around.

## West Virginia (`adapters/wv_wvlegis`)

- **Sources.** The Legislature's own site, all allowed by `www.wvlegislature.gov/robots.txt`:
  - Interim committees:
    `www.wvlegislature.gov/committees/interims/intcomsched.cfm?day1=MM/DD/YYYY` answers a
    seven-day window with each meeting's convene and adjourn time, committee, location and its
    official agenda link (`Agenda.cfm?recid=...&abb=...`).
  - Standing committees:
    `www.wvlegislature.gov/committees/house/house_com_agenda_all.cfm` and
    `.../senate/senate_com_agenda_all.cfm` give the recent and upcoming agendas with the date,
    time, room and agenda text inline.
  - Previous agendas: each committee's
    `house_com_agendas.cfm?chart=<code>` (or the Senate's `senate_com_agendas.cfm?Chart=<code>`)
    keeps every meeting the site still publishes, each row linking to its agenda page. The
    committee codes come from the House and Senate committee pages.
- **Live.** Every due start reads two weeks of the interim schedule and both recent-agenda pages,
  fetches each interim meeting's agenda page for its measures, and writes every meeting. A future
  meeting that leaves that full list is marked cancelled; a past meeting keeps its row. It is an
  extra `fast.run_cycle` with its own cursor and the registry pace, and the first load is silent.
- **Backfill.** `python -m kestrel_ingest.adapters.wv_wvlegis.hearings_backfill` walks the
  interim schedule one week at a time from January 2025, then each House and Senate committee's
  Previous Agendas table. It is silent, resumable through its cursor, and idempotent. The
  coordinator runs it after merge; it is not run here.
- **Meeting.** Eastern time (rule 7); the standing committee's chamber (`wv-lower`/`wv-upper`)
  and, for an interim or joint committee, the joint committee (`None`); the committee by name;
  the room; `scheduled`, `changed` or `cancelled` from the page's own markers, and `held` for a
  past meeting read from a Previous Agendas table (the archive is the record that it happened).
  The meeting key is the committee, day and start minute:
  `wv-wvlegis:hearing:<committee>:<YYYYMMDD>:<HHMM>`. A measure the agenda names (`HB 4603`,
  `SB 197`, `Com Sub for SB651`) is linked by identity in the year session (West Virginia's
  sessions are annual: `2026`); only the measure number is stored, never the prose or a
  presenter's name (rule 11).
- **Freshness.** `wv-wvlegis`, 15 minutes in session; cron starts it every 15 minutes and it runs
  every 30 between sessions.

## DC (`adapters/dc_lims`)

- **Source.** Decision 0045 found `lims.dccouncil.gov/robots.txt` disallowing every path for
  every agent, so the Hearing Management System is off limits even though `DC_API_KEY` exists.
  The Council's own public site, `dccouncil.gov`, allows every path, and its WordPress events API
  publishes the same hearing notices:

  `dccouncil.gov/wp-json/tribe/events/v1/events?start_date=YYYY-MM-DD&end_date=YYYY-MM-DD&per_page=50&page=N`

  The package keeps the work order's `dc_lims` name; the source it reads is `dccouncil.gov`.
- **Which events.** The hearing categories are `public-hearing`, `performance-oversight-hearing`,
  `budget-oversight-hearing` and `roundtable`. The title names the committee ("Performance
  Oversight Hearing: Committee on Health", "Judiciary & Public Safety Public Hearing"); the
  description names the legislation ("Bill 26-0065", "PR26-23", "Proposed Resolution 26-22").
  Only those measure numbers are stored (rule 11).
- **Live.** Every due start reads today back two weeks and four months ahead, writes every
  hearing, and marks a future hearing that leaves the list cancelled. A past event is `held`.
  The first load is silent.
- **Backfill.** `python -m kestrel_ingest.adapters.dc_lims.hearings_backfill` reads the API one
  month at a time from January 2025. It is silent, resumable through its cursor, and idempotent.
  The coordinator runs it after merge.
- **Meeting.** Eastern time; chamber `dc-council` (the Council is the District's one chamber);
  the committee by name; the venue; `scheduled`, `changed` or `cancelled` from the title and
  description, and `held` for a past event. The source key is the event id:
  `dc-council:hearing:<event id>`. The session is the Council period (`26` for 2025-2026, `27`
  for 2027-2028).
- **Freshness.** `dc-council`, 15 minutes in session; cron starts it every 15 minutes and it runs
  every 30 between sessions.

## Consequence

- The two adapters are registered with `primary=False`, so `pipeline.precedence` still names no
  fast source for West Virginia or DC; Open States keeps their bills.
- Migration `k516_hearing_sources` adds the two `ingest.freshness_targets` rows and
  `packages/schema/schema.sql` carries the same rows.
- `infra/cron/crontab` gets one line each and `apps/web/lib/sources.ts` names both sources in
  plain words.
- Tennessee has a recorded finding and no code.
- The tests are `services/ingest/tests/test_k516_wv_hearings.py` and
  `test_k516_dc_hearings.py`; each parses its recorded fixtures, writes a live meeting and its
  agenda, repeats the payload with no new event, runs and resumes a silent backfill, and cancels
  a dropped future meeting without touching a past one.
