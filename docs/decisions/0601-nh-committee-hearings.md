# 0601 New Hampshire committee hearings from the General Court calendar

- Date: 2026-12-05
- Task: K-548
- Builds on: decisions 0149, 0150, 0565, 0595

## Context

New Hampshire had no rows in `core.hearings`. K-515 (decision 0565) found that the General
Court's only official committee schedule is the House and Senate meeting calendar behind
`gc.nh.gov/house/schedule/dailyschedule.aspx` and `/senate/schedule/dailyschedule.aspx`, whose
`CalendarWS.asmx/GetEvents` service returns current and future events only and keeps no archive.
K-515 therefore skipped the state. That was the wrong call: storing each hearing as it is posted
builds New Hampshire's past hearings from now on, and the event details pages carry the agenda
bills the feed itself lacks.

The service has one SOAP operation, `GetEvents`, with no parameters. It answers a JSON array
with `title` ("committee : location"), `start`, `end`, `backgroundColor`, a relative
`url` to `eventDetails.aspx?event=<id>&et=2`, and `allDay`. The daily-schedule page's own legend
gives the colours: blue is a hearing, green a meeting, orange an executive session, and red a
committee of conference. The details page names the committee, date, time, building and room,
and renders an assigned-bills grid as `HB212`-style links.

The page's JavaScript asks `GET CalendarWS.asmx/GetEvents`, but that path answers HTTP 500 to a
non-browser client. The service's WSDL documents the SOAP POST to `CalendarWS.asmx` with the
`GetEvents` action, which answers 200 and the same JSON string; the adapter uses that documented
shape.

## Decision

1. **Source.** The General Court's own keyless calendar service, read with a SOAP POST to both
   the House and Senate copies. Free sources are pre-approved (decision 0369). `robots.txt`
   asks for `Crawl-delay: 11`, which the shared `PoliteClient` obeys, and the rule 13
   User-Agent is sent.
2. **What is a hearing.** Only the calendar's committee events are kept: a blue hearing, an
   orange executive session, or a red committee of conference. A green meeting, a floor session,
   and an event marked `NON-LEGISLATIVE` are skipped. The details page for each kept event gives
   the building, room and assigned bills; a bill is stored by the General Court's own identity
   (`HB212` -> `HB 212`), never by a title, and no individual's name is stored (rule 11).
3. **Chamber.** The two answers carry the chamber: an event only the House answer lists is
   `nh-lower`, one only the Senate answer lists is `nh-upper`, and one both list is a joint
   meeting with no chamber and `kind = joint_committee`, as every other adapter stores a joint
   committee (the chamber seeds have no joint chamber). A committee of conference is joint
   whichever answer lists it. The committee is linked by name through the resolver
   `commit_meeting` uses (K-510); a name no roster row fits is kept once under the source's
   key. The adapter never writes `core.committees` itself.
4. **Meeting.** Eastern time, the committee from the details page, the building and room as the
   location, and the details page as the agenda URL. Status is `cancelled` for a
   `==CANCELLED==` marker, `changed` for `==REVISED==`, `==ROOM CHANGE==` and the like, `held`
   once its start is past, and `scheduled` otherwise. A meeting that leaves the answer while
   still ahead is cancelled by `cancel_missing_meetings`. A meeting that leaves after its start
   is kept `held` from the cursor's record.
5. **Raw first.** Both answers and every details page go to R2 and `ingest.raw_objects` before
   parsing (rule 3). A payload whose SHA-256 is unchanged is not stored again (rule 4).
6. **Live and backfill.** The live step runs inside the existing New Hampshire run as a paced
   extra step; no cron line changed and `infra/` was not touched. The first run (no cursor) is a
   silent backfill (rule 5). `python -m kestrel_ingest.adapters.nh_gencourt.hearings_backfill`
   reads the same answer silently, resumably and idempotently.
7. **History.** The feed keeps no archive and has no date parameter. New Hampshire's stored
   hearing history therefore starts at the feed's earliest date, the first current-or-future
   event it returns when the adapter first runs; there is no earlier hearing to read. The
   calendar answers for 2026-12-05 held events from 2026-11-06 to 2027-05-05 and only green
   meetings on that day, so the adapter stores nothing until a committee hearing is posted.
8. **Source keys.** `nh-gencourt:hearing:<event-id>`, unique to these rows and stable between
   the live step and the backfill. `cancel_missing_meetings` therefore touches only them.

## Consequence

- New Hampshire hearings reach `core.hearings` from the official calendar, with the bills on
  each agenda, from the first run onward. Past hearings build up as the source posts them; no
  archive before that first answer exists to backfill.
- The tests are `services/ingest/tests/test_k548_nh_hearings.py`, on fixtures recorded once
  under `services/ingest/tests/fixtures/nh_gencourt_hearings/`.
- No migration, no schema change, and no new cron line were needed.
