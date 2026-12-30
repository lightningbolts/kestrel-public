# 0153: The House floor from the Clerk's summary, settled by BILLSTATUS, and faster roll calls

- Task: K-106
- Date: 2026-11-26
- Builds on: decision 0152 (Senate floor hints and how the official record settles them), 0151
  (section 1, the K-106 rows), 0150 (the fast adapter framework), 0149 (section 1, and its open
  question on House floor deduplication), 0015 (the Congress roll call runner)

## Context

The House Clerk posts each floor action to `clerk.house.gov/floor/<YYYYMMDD>.xml` within seconds
(decision 0149 measured a median of 0.2 minutes from the floor time to the last edit). The file
is free, has no key and no robots.txt (404), and answers a conditional GET of its own ETag with
an empty 304 (checked again on 2026-11-26 while recording the fixtures). Each action carries its
BILLSTATUS action code (`act-id`), its time to the second, the bill it is on, and, for a recorded
vote, a link that names the roll call.

BILLSTATUS brings the same actions hours to a day later. Its "House floor actions" rows copy the
Clerk's text, but not always word for word: it adds the Congressional Record pages
("Considered as unfinished business. (consideration: CR H6294-6295)"), and the Library of
Congress adds a second row for a passage ("Passed/agreed to in House: On motion to suspend the
rules ..."). Rule 8's `action_hash` therefore cannot match a Clerk action to its BILLSTATUS rows,
and `core.bill_actions` does not store the action code. Decision 0149 left this for K-106 to
settle, and the owner asked that the House settle its rows the way the Senate's press gallery
hints do (decision 0152), so both chambers work alike.

## Decision

1. **A Clerk result is a hint in `core.early_actions`, not a `core.bill_actions` row.**
   BILLSTATUS stays the one writer of a Congress bill's action list.
   - Writing the Clerk's actions into `core.bill_actions` would give the bill page two rows for
     every House floor step, one from each source, because the hashes differ. It would also let
     the BILLSTATUS commit, which owns the list, mark the Clerk's rows removed when its own
     payload lacks them.
   - As a hint, a Clerk result is confirmed or corrected by BILLSTATUS through decision 0152's
     `settle`, with the same rules as the Senate: one alert per result, a confirmation sends
     nothing, and a mismatch sends exactly one correction, whichever of the two BILLSTATUS rows
     (the House row and the LOC row) comes first.
   - The Clerk's summary is the House's own record, so its alert names the source ("House Clerk
     floor summary") but does not say "not yet the official record". `pipeline.early` lists such
     sources in `OFFICIAL_SOURCES`, and the payload has `official: true`. The email, Slack
     message, and activity feed print "(from the House Clerk floor summary)" after the line.

2. **Which actions become hints.** An action on a bill (`action_item` names one) whose text
   names an outcome on the bill itself. `floor_kind` reads the House's wording, from the Clerk
   and from BILLSTATUS alike, as these kinds:
   - `final`: "On passage Passed by the Yeas and Nays: 392 - 18", "On motion to suspend the rules
     and pass the bill[, as amended] Agreed to by ...", "On motion to suspend the rules and agree
     to the resolution ...", "On agreeing to the resolution Agreed to by ...";
   - `concur` (new): "On motion that the House [suspend the rules and] agree to the Senate
     amendment ...", and "On agreeing to the conference report ...";
   - `recommit` (new): "On motion to recommit [with instructions] Failed by ...".

   "Failed" or "Not agreed to" is a result that did not prevail. The tally comes from "by the
   Yeas and Nays: (2/3 required): 401 - 0" or "by recorded vote: 220 - 205"; a voice vote has
   none. Votes on amendments, the previous question, motions to reconsider or table, debate, and
   every procedural line are skipped: they come from BILLSTATUS as before. Migration 0030 adds
   `concur` and `recommit` to the `family` check.

3. **The day of a result** is the calendar date of its `action_time` (Eastern, rule 7), which is
   what BILLSTATUS prints for the same action. A sitting that runs past midnight files its late
   actions under the legislative day's file, but they keep their own calendar date.

4. **The runner** (`adapters/us_house_floor/live.py`, `us-house-floor`):
   - Cron starts it every minute and again 30 seconds later, so the file is read every 30
     seconds. Each start makes one conditional GET of today's file and one of each earlier day
     (up to 3) that the Clerk has not marked finished (`legislative_day_finished`).
   - A 304 stores nothing (rule 4). A 404 is a day the House does not sit. A 200 whose bytes match
     the last read stores nothing either. A changed file is stored raw before it is parsed
     (rule 3) and is read again in full: a result already sent updates its row silently, and
     only a new result, or a flipped outcome on a pending one, alerts (decision 0152, point 3).
   - The first run, with no cursor, is a silent backfill (rule 5).
   - It is registered in `fast/registry.py` with `primary=False`, because it owns no bills.

5. **Faster roll calls.** The floor runner keeps the highest roll call number per year that the
   file names. The `us-votes` runner reads House roll calls in order up to that number, instead
   of probing blind until one is not posted. If the floor runner has not checked in the last
   hour (it is off or failing), the House half probes blind as before. The Senate vote menu is
   read with a conditional GET: a 304 stores nothing and still lets a vote the menu listed, but
   that was not posted yet, be read. The menu should be read every 5 minutes, so the votes cron
   line moves from every 15 to every 5 minutes. That line is committed commented out, beside the
   current 15-minute line, until the owner switches them.

6. **Freshness targets** (migration 0030, `schema.sql`, spec section 5): 2 minutes for
   `us-house-floor` in session, and 15 minutes (was 60) for `us-votes`. The current 15-minute
   votes line already meets the new target at the health check's 5-minute cadence (runs at :07,
   :22, :37 and :52; the oldest success a check sees is about 13 minutes old), so lowering it
   opens no incident before the owner switches the lines.

7. **Fixtures** (`tests/fixtures/us_house_floor/`), recorded once on 2026-11-26 on the archbox
   with the rule 13 User-Agent at 1 request per second: the floor files of November 12, 17, 18
   and 19, 2026. The test for an edited file uses the November 12 file cut where the Clerk stood
   at 10:59 AM, before it added the roll call link to the H.R. 2102 passage line (its
   `update-date-time` is 11:07). The Clerk keeps no history, so the README says that file was
   made from the recorded one, not recorded. The confirm and correct tests use the existing
   BILLSTATUS file of H.R. 4464 (`tests/fixtures/k07`), which holds the official record of the
   November 19 vote, and the existing House roll calls 326 and 327.

## Consequences

- A House floor result on a bill Kestrel holds can reach an alert within about a minute of the
  Clerk's post, instead of hours later from BILLSTATUS. BILLSTATUS then confirms it silently.
- Stage changes still come only from BILLSTATUS. A user whose rule follows stages gets the stage
  change once, when BILLSTATUS carries the passage.
- Procedural House floor steps (consideration, debate, the rule's adoption as a step on the bill
  it governs) still reach Kestrel only from BILLSTATUS. Making them early too would need a match
  on the action code, which `core.bill_actions` does not store; that is a later choice.
- The LIS part of K-151 writes official `core.bill_actions` rows, and its actions settle Senate
  hints the same way BILLSTATUS's do.
- Migration 0030 follows 0029. Open pull requests hold 0027 and 0028; whichever merges first, the
  others rebase and renumber their `down_revision`.
- Nobody contacted the Clerk.
