# 0246: Vermont milestones from the Bills Passed lists

- Task: K-156
- Date: 2026-11-27
- Builds on: decision 0151 (the VT row), 0149 (section 1), 0150 (the fast adapter framework),
  0152 and 0153 (hints settled by the official record), 0098 (the Vermont roll call reader),
  0092 (free official sources), 0045 (legislature-issued keys)
- Owner's approval: the owner approved the decision 0149 build order on 2026-11-26 and chose to
  build every adapter in parallel, one session per task.

## Context

K-156 asked first whether `/bill/passed/`, `/bill/released/` and `/bill/bills-in-out-committee/`
on legislature.vermont.gov are rendered on the server and not filled from a disallowed loader.
The check ran on 2026-11-27 from the archbox. Each URL was fetched once, 31 seconds apart, as
`Kestrel/0.1 (+https://github.com/lightningbolts/kestrel)`. robots.txt asks for
`Crawl-delay: 30` and disallows `/bill/loadBillDetailedStatus/`, `/bill/loadBillRollCalls/`,
`/bill/loadBillRollCallDetails/` and `/bill/loadBillsIntroduced/`. What we found:

| Page | Rendered on the server? | Rows come from | Allowed? |
| --- | --- | --- | --- |
| `/bill/passed/<year>` | No, three empty tables | `bill/loadBillsPassed/<year>/house`, `/senate`, `/both` (JSON) | Yes |
| `/bill/released/<year>` | No | `bill/loadBillsReleased/<year>` (JSON) | Yes. It is `{"data":""}` for 2026 and 2024 out of session. |
| `/bill/bills-in-out-committee/<year>` | Yes, but only a list of committees | each `/committee/bills/<year>/<id>` page, whose tables load from `committee/loadBillsIn` and `loadBillsOut` | Yes, but no row has a date |
| `committee/loadHistoryByBill/<year>` (`LegislationId`) | (a loader on the bill page) | JSON | Yes, but it lists committee meetings (date, committee, hearing type), not actions |

The bill status page also loads its action list from `loadBillDetailedStatus`, which is
disallowed. The site has a documented API (`/docs/api/v1`, `/swagger/api/v1/swagger.json`:
`/api/v1/bill/list` and `/bill/id`). It answers "No token in authorization header." That token is
the "keyed" part of Vermont; no key was asked for or used.

So the lists are not rendered on the server, but no loader they use is disallowed. We read the
task's test as being about robots.txt, which the parenthesis says, and built on the allowed JSON
loaders. If the owner meant "rendered on the server" strictly, this adapter should be turned off
and the task closed with this note. The cron line is off either way.

## Decision

1. **Source: the House and Senate Bills Passed lists only.** Each row of
   `loadBillsPassed/<year>/house` or `/senate` is a bill that chamber passed, with
   `SortMeetingDate` (the day, Vermont time, rule 7), the bill number, and an act number once it
   is law. The House list holds the Senate bills the House passed, and the other way round.
   - Checked against the recorded roll calls (decision 0098): H.955's Senate third reading, roll
     call 175 of May 26, 2026, is on the Senate list as May 26. H.660's Senate row (May 13) is the
     day of its Senate amendment roll call 150.
   - `/both` is left out. Its day is the day the second chamber passed the bill, or the day of a
     later concurrence or conference report, so it is not one clear action.
   - `bills-in-out-committee` is left out. The committee tables have no dates, a bill's day would
     be made up, and the lists take about 40 requests (20 minutes at 30 seconds each).
   - `loadHistoryByBill` is left out. It lists committee meetings, not milestones.
   - `bill/released` is left out. It is empty out of session, so there is no filled list to
     record a fixture from (rule 14), and Open States already brings new bills. Its fixture and
     parser wait for January.
   - The parser checks the shape (`{"data": [...]}` or `{"data": ""}`, a readable bill number,
     an `M/D/YYYY` day) and stops that list with a clear error when it changes, because the
     loaders are undocumented (decision 0149, section 1, rule 9).
   - Bill numbers: `H.955` gives H 955, `J.R.S.56` gives JRS 56, and `PR.3` (a proposal of
     amendment to the constitution) gives PR 3. That is the type without its dots, as Open States
     splits it.

2. **A hint source, settled by Open States.** Open States still owns Vermont's bills and their
   action lists, because the action list is behind a disallowed path. Each row on a bill Kestrel
   holds becomes a `core.early_actions` row, family `final`, from source
   `vt-legislature-milestones`, reusing decision 0152.
   - A new row writes one `action.added` event through `core.record_event()`. Its key is
     `early:vt-legislature-milestones:<day>:final:yes`, its description is "Passed the House" or
     "Passed the Senate", its `source_label` is "Vermont General Assembly, Bills Passed", and it
     carries the act number when there is one.
   - The list is the legislature's own record, so it is in `OFFICIAL_SOURCES`. Its alert does not
     say "not yet the official record".
   - `settle` now runs for Vermont commits too (`SETTLED_JURISDICTIONS`). Open States words a
     passage many ways ("Read 3rd time & passed", "... in concurrence with proposal of
     amendment"), so on `vt-lower` and `vt-upper` the official kind comes from the action's
     classification: `passage` is a passed `final`, `failure` a failed one (`official_kind`).
     Congress still reads the wording, unchanged.
   - When Open States later brings the passage with the same chamber and day, the hint is
     confirmed and Open States' `action.added` is dropped, so one alert goes out. A failure on
     that day corrects the hint with one correction. A hint whose day Open States gives
     differently stays pending, and then both alert. The live check in January measures how
     often that happens.
   - A hint never moves a bill's stage. `stage.changed` still comes from Open States.
   - The adapter is in `fast/registry.py` with `primary=False`, so it never becomes Vermont's
     primary source. `ROLL_CALL_SOURCE` and the roll call reader (`vt_legislature.live`,
     decision 0098) are unchanged.

3. **The runner** (`kestrel_ingest.adapters.vt_legislature.milestones`):
   - Each start makes three requests at the 30 second delay: robots.txt and the two lists.
   - It keeps each list's SHA-256 in its cursor and stores a list raw (rule 3) only when its
     bytes changed. An unchanged poll writes only the run log (rule 4). The loaders send no
     ETag or Last-Modified today, and `fetch_if_changed` uses them if they ever do.
   - The biennium is the site's year, the second year: 2026 for 2025-2026, 2028 from January
     2027.
   - Rule 5: the first run (no cursor) is a silent backfill. A live run also stores silently a
     passage more than 7 days old, so a bill that reaches core late never alerts on history.
   - A bill Kestrel lacks is counted and skipped. Open States brings it with its own alert.
   - A list with a changed shape is stored, reported, and read again next time. The other list
     still runs, and the run ends `partial`.
   - Cron would start it every 10 minutes in session and once a day out of session (decision
     0020). With a minute of requests, a new row is stored about 11 minutes after it is posted in
     the worst case, inside the 30-minute target (`ingest.freshness_targets`, migration
     `k156_vt_milestones`, spec section 5). The line is in `infra/cron/crontab`, commented out,
     until the owner turns it on (decision 0149, section 1).
   - It shares the host's pacing with the roll call reader through `PoliteClient`'s shared lock
     (decision 0079), so the two never break the 30 second delay together.

4. **Keys.** The adapter uses no key. The `/api/v1` token is not needed for the lists. If Vermont
   ever issues one, it goes into a production GitHub Actions secret only, with the state skipped
   when it is missing (decision 0045), and it needs its own task.

5. **Fixtures.** `passed-house.json.gz` (236 rows) and `passed-senate.json.gz` (223 rows) were
   recorded once on 2026-11-27 with `python -m kestrel_ingest.adapters.vt_legislature.record_passed`.
   The site keeps no history of a list, so the change detection tests make the list "before" a
   day from the recorded list, with that day's rows and later ones taken out. Vermont is not in
   session, so the fixtures are the 2025-2026 session's final lists, and the live check waits for
   January 2027.

## Consequences

- A Vermont chamber passage on a bill Kestrel holds can alert within about 11 minutes of the
  list's update, instead of Open States' 6 hours. How soon the site updates the list after a
  floor vote is not known yet. The January live run measures it.
- Committee reports, introductions and governor's actions still come only from Open States.
- Still to check in a live run: the lists' update delay in session; that the House and Senate
  list days match Open States' passage days, so hints are confirmed and not sent twice; and the
  released list's shape once it fills.
