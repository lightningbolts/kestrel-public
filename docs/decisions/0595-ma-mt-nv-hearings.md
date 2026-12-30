# 0595 Massachusetts, Montana and Nevada hearings reach core

- Date: 2026-12-05
- Task: K-545

## Context

`core.hearings` held no row for Massachusetts, Montana or Nevada, although each adapter already
parsed the source's hearings. Each lost them in a different place.

**Massachusetts.** `bills.parse_hearing_ids` and `bills.parse_hearing` read `/api/Hearings` and
`/api/Hearings/<id>`, but the live runner used the result only to make the agenda's bills hot.
No `HearingSnap` was put on a `BillSnapshot`, and the committer never saw the hearing, so no row
was ever written. The parser also kept only the day and the status, not the start time, room or
committee.

**Montana.** `mt_legmt.parse.snapshot` put its hearings on the snapshot and the committer wrote
them, but the hearing named its committee without a source key, so `core.hearings.committee_id`
was null. The live cursor also had no path to re-read a past hearing: a bill whose bytes were
seen before is not read again, so a hearing that was missed (or that predates the first run)
stayed missing. There was no backfill command.

**Nevada.** The Overview tab's hearings were on the snapshot too, with the same missing committee
key, and the runner's `seen` SHA skips a bill whose Overview has not changed. As in Montana there
was no way to read the past hearings the source still publishes.

A live run records a new hearing's `hearing.scheduled` (and a change's `hearing.changed`) through
`core.record_event()` for each agenda bill, as every other adapter's hearings do, so Massachusetts
readers get the same hearing alerts. `test_k420_ma_malegislature_bills` asserted only the bill's
action event because Massachusetts stored no hearings when it was written; it now also expects
the hearing event. A backfill writes no event at all (rule 5).

## Decision

1. **Massachusetts** keeps the whole hearing: start time in Eastern time, room, committee and
   its `HearingHost.CommitteeCode`, the chamber its name starts with (Joint, House or Senate),
   and its agenda bills. The live bill runner writes each parsed hearing and its agenda items
   through the committer's hearing writer as history, during the same run that made its bills
   hot. `bills.snapshot` also accepts a hearing map, so a caller that holds the hearings can put
   them on the snapshot.
2. **Montana and Nevada** give each hearing a committee source key
   (`<source>/committee/<id>`), so the committer links `core.hearings.committee_id` to the stored
   committee (or creates it). The rest of the hearing row is unchanged.
3. **A past-hearings backfill** for each adapter:
   `python -m kestrel_ingest.adapters.<adapter>.hearings_backfill`.
   It reads every hearing the source still publishes from 2025-01-01 on, as a `backfill` run:
   no events and no deliveries (rule 5). It keeps its own cursor, saves it every 25 hearings or
   bills, and resumes from it; `--limit` (or the `limit` argument) stops a short pass for a test.
4. Massachusetts reads `/api/Hearings` and each hearing; Montana sweeps a session's bills and
   reads each bill's hearing list; Nevada walks the session's bill tree and reads each Overview.
   Every payload is stored raw first (rule 3), and the commands use `PoliteClient` and the rule
   13 User-Agent, so robots.txt and the host's crawl delay still apply.
5. A hearing whose agenda names a bill core does not hold yet is skipped and counted. The live
   runner writes it when the bill is first read.

## Consequence

- The three states get `core.hearings` rows with the committee, chamber, local time and agenda
  bill, matching the states whose adapters already stored hearings.
- The backfill can be run once per state now; it is not a cron job, because past hearings do not
  change. Running it again reads nothing new from its cursor, and running it without its cursor
  writes the same rows with no new event.
- A live Massachusetts hearing alerts its agenda bills once; the past-hearings backfill never does.
