# 0235: The Oregon fast adapter

- Task: K-119
- Date: 2026-11-26
- Builds on: decision 0149 (fast adapter survey, section 1, the OR row), 0150 (the shared fast
  adapter framework), 0014 (source precedence; Oregon is Open States' live proof state), 0003
  (the fixture recording User-Agent)

## Context

On 2026-11-26 the owner approved the order in decision 0149 and chose to build every adapter in
that list in parallel, each as its own task, rather than one at a time. K-119 is the Oregon row.

The Oregon Legislature publishes OLIS through a keyless OData service at
`https://api.oregonlegislature.gov/odata/odataservice.svc/`. It is the Legislature's own system
and the same API the Open States Oregon scraper reads, so it is free, official, and needs no key
(AGENTS.md rule 1). Both hosts answer `robots.txt` with 404, so nothing is disallowed; the
adapter still keeps to 1 request per second (rule 12) through the shared pacing.

What the server does, found while recording the fixtures:

- `$format=json` returns every matching row at once, with no `odata.nextLink` (3,960 rows came
  back in one response).
- `$expand` accepts at most 4 navigation properties per query.
- A query string over about 2,000 characters returns an IIS 404.
- `CreatedDate` and `ModifiedDate` are Pacific time with no offset. A new row has a null
  `ModifiedDate`.
- A filter on a navigation property (`CommitteeMeeting/ModifiedDate`) works.
- A floor vote's `VoteText` on the history action ("Ayes, 50; Nays, 3--...; Excused, 5...")
  arrives before its `MeasureVotes` rows (85 minutes earlier in the recorded afternoon).
- Joint Ways and Means files each vote twice, under two `CommitteeReportId`s, with identical
  member rows.

## Decision

1. **Change lists.** Each run polls 8 tables with `$filter` on `CreatedDate gt <mark>` or
   `ModifiedDate gt <mark>`, restricted to the tracked sessions: MeasureHistoryActions,
   MeasureVotes, CommitteeVotes, Measures, MeasureDocuments, MeasureSponsors,
   CommitteeAgendaItems, and CommitteeAgendaItems again filtered on their `CommitteeMeeting`'s
   dates (this covers the task's CommitteeMeetings: a meeting moved or cancelled changes the
   meeting row, not the agenda item). MeasureSponsors is added because a sponsor change touches
   only that table. Each change list is stored raw before it is read (rule 3).
2. **Overlap and digests.** Each poll re-reads 10 minutes before the table's high-water mark,
   because a row can be stamped a little before it is committed. A row already handled is
   remembered by a digest of its content in the cursor and does not fetch its bill again; the
   digests older than the lowest mark less the overlap are pruned. A response with
   `odata.nextLink` fails the run rather than miss rows.
3. **Batches.** Changed bills are fetched in batches of at most 50 bills and 1,800 characters of
   URL. The bill filter groups bills by prefix and joins consecutive numbers into one range
   clause. Each batch is two requests, to stay under the expand limit: Measures with sponsors,
   documents and history actions with their votes, and CommitteeAgendaItems with committee votes
   and the meeting and committee. A quiet poll costs 8 requests, so a run every 2 minutes finishes
   in about 10 seconds.
4. **Vote text first.** A floor vote is stored as soon as its history action carries `VoteText`,
   with the reported counts parsed from the text and no casts. When the `MeasureVotes` rows land,
   the casts are added to the same vote (key `or-olis:<session>:floor:<MeasureHistoryId>`), so
   the alert fires once, when the result is first known. Excused and Excused for Business of the
   House both map to excused. An unknown label in the text leaves the counts empty and the casts
   decide.
5. **Committee votes.** Keyed by `CommitteeAgendaItemId`; the duplicate Ways and Means rows are
   merged by (member, vote). A joint committee's vote is credited to the chamber that held the
   bill that day, from the history.
6. **Hearings** are keyed by committee and start time, and carry only scheduled or cancelled, so
   a snapshot does not change just because a day passed.
7. **Sessions.** The adapter tracks Oregon's `core.sessions` rows with an OLIS key
   (`^\d{4}[RS]\d$`) from this year or last year. Open States creates those rows; the adapter
   does not. The first run with no cursor is a silent backfill of every tracked session (rule 5).
   A session that appears later is listed in full as a live run, because its first bills are news.
   A bill that fails is retried on the next runs, up to 10, then reported and dropped.
8. **Precedence.** `or-olis` is registered in `fast.registry` for Oregon, so
   `precedence.primary_source` names it and Open States becomes the backstop (decision 0014).
   Both sources match a bill by jurisdiction, session identifier, type and base number, and an
   action by its hash (rule 8); the OLIS fields the adapter uses are the ones Open States' Oregon
   scraper uses (ActionText, ActionDate, Chamber), so the same action from both writes one event.
   The test `test_open_states_and_the_fast_adapter_write_each_event_once` proves it on the
   fixtures.
9. **Freshness and cron.** `ingest.freshness_targets` gets `('or-olis', Oregon, 5 minutes, in
   session only)`. The cron line runs every 2 minutes and is committed commented out, until the
   owner turns it on.
10. **Fixtures** were recorded once (`python -m kestrel_ingest.adapters.or_olis.record`) for six
    bills of the 2026 session over the afternoon of 2026-03-06, with the decision 0003 recording
    User-Agent because the archbox has no `KESTREL_BOT_DOMAIN` or `SCRAPER_CONTACT_EMAIL`.

## Consequence

- An Oregon action, vote or hearing reaches `core.bill_events` within one cron interval
  (2 minutes) plus the run time (about 10 seconds for a quiet run) of its `CreatedDate`, instead
  of waiting for Open States' pass.
- Known gaps:
  - Committee rows from OLIS (`or-olis:<code>`) and from Open States have different source keys,
    so Oregon committees appear twice in `core.committees` until committees are matched across
    sources.
  - Committee sponsors (MeasureSponsors rows that are not members) are skipped; only member
    sponsors are stored.
  - A session must exist in `core.sessions` before the adapter reads it, so a new session waits
    for Open States' first pass.
- Not proven without a live worker: the real latency from `CreatedDate` to event, the first
  production backfill's size and time, and the cron line, which stays off.
