# 0548 Arizona testimony from the Request to Speak service

- Date: 2026-12-05
- Task: K-497 (follows decisions 0522, 0540 and 0546)

## Context

Arizona's committee sign-ins come from the Legislature's Request to Speak system. Its web pages are on apps.azleg.gov, whose robots.txt disallows `/`, so decision 0521 listed Arizona's testimony as blocked. The Legislature's written grant for the legservice service (decision 0540) covers `/xml/legservice.asmx`, and that service offers three testimony operations: `RequestToSpeakBySessionIDBillNum` (one bill), `RequestToSpeakBySessionIDFromDate` and `ForAgainstNeutralBySessionIDFromDate` (from a day).

The coordinator recorded all three on Kestrel-1 on 2026-12-04 (`record --testimony --session 130 --day 2026-02-02`, K-497 part 1) for the eight fixture bills of the 57th Legislature's second session. What came back:

1. **The per-bill answer has every sign-in on the bill**, in every committee that put it on an agenda: one `RTS` element each, with `CommitteeName`, `AgendaDate` (a date, no time), `BillNum`, `Representing` (`Self`, or organizations separated by commas), `Opinion` (For, Against, Neutral), `BeHeard`, `Testified` (1 when the person spoke), `PosDate`, the person's `First_Name` and `Last_name`, and an optional `Comment`. The eight answers hold 1,104 sign-ins: 1,049 of them `Self`, and 37 distinct organization strings, none of them a person's name. HB 2001 and HR 2001 have none.
2. **Both `...FromDate` operations answered HTTP 504** (an HTML gateway page) for a window of about two months.
3. **The answer names no chamber.** Four committee names are used by both chambers in the session: Rules, Education, Government, and Health and Human Services.
4. A city or town is written surname-first (`BUCKEYE, CITY OF`), and one organization carries a comma inside its name (`CHISPA ARIZONA, A PROGRAM OF LEAGUE OF CONSERVATION VOTERS, INC`).

## Decision

1. **Read the per-bill operation only.** It holds every sign-in on the bill, so the runner needs nothing else. The `...FromDate` operations are not read: both answered 504 when recorded, so no fixture of a good answer exists (rule 14), and a day window would only tell the runner which bills to ask about, which the bills' own action dates already do. A follow-up can record a shorter window if the per-bill rotation ever proves too slow.
2. **New module** `kestrel_ingest.adapters.az_legservice.testimony`, run hourly from cron (minute 41) under its own lock. A session not yet read in full is read bill by bill as a backfill, with the cursor saved every 25 bills, so a run stopped for time resumes. After that, each in-session start reads the bills with an action in the last 14 days and then the longest unread, 300 calls at most (about five minutes at the service's one call a second, decision 0545). `--backfill <session>` reads a past session's unread bills once. Out of session with no backfill, nothing runs.
3. **Store raw first, then write through `testimony.store`**, as Texas does (decision 0522). Each answer goes to R2 and `ingest.raw_objects` first (rule 3); the sign-ins being public, decision 0522 covers storing them as received. An answer byte for byte the same as the bill's last one writes nothing (rule 4).
4. **Names stop in the parser (rule 11).** The person's first and last name are read only to take that name out of an organization string (`tx_witness.parse.clean_orgs`); the comment is not read. Organizations go to `core.testimony` by name, individuals to `core.testimony_counts` as counts by position and mode.
5. **Hearings.** One per chamber, committee and agenda date, keyed `az-rts/<session>/<chamber>/<committee>/<date>` and shared by every bill heard there, at midnight in Phoenix with `timed` off (the answer gives no time). A committee name only one chamber has gives its chamber. A name both chambers have takes the chamber of the committee the bill's stored actions name, else the bill's own chamber. When a bill's answer no longer names a hearing, its item there is dropped (`drop_items`).
6. **Positions and modes.** For is pro, Against con, Neutral other. `Testified` 1 is `testify`; anything else is `position_only` (asking to speak, `BeHeard`, is not speaking).
7. **Organization strings.** `Self` pieces are dropped. A piece that starts `CITY OF`, `TOWN OF`, `COUNTY OF`, `VILLAGE OF`, `STATE OF` or `A PROGRAM OF` (and the like) joins the piece before it.
8. **No events** (decision 0522): a sign-in is not news, so no run can send an alert (rule 5).
9. **Fixtures carry no names.** Before the recorded answers were committed, every `First_Name` was set to `Witness`, every `Last_name` to a placeholder numbered per person within the file (`W0001`, ...), and every `Comment` to `(withheld)`. The tests check that no table holds any of these.
10. **The web page.** `TESTIMONY_READ` gains `az: { adapter: "az-rts" }`, and Arizona leaves the blocked-testimony list in `lib/blockedSites.ts`: its "Who signed in" panel shows the sign-ins, or "not loaded yet" until the adapter's first run.

## Consequence

- Arizona bills get testimony records like Texas bills: organizations by name with their position, and counts of individuals.
- The first in-session start backfills the current session (about 2,200 calls, some 40 minutes, across starts). The 57th Legislature's sessions are read with `--backfill 57th-2nd-regular` and `--backfill 57th-1st-regular` (about 2,200 calls each).
- Each start costs the service up to 300 calls an hour beside the bill adapter's own; both share the service's one-a-second pacing key, so together they never go faster than that.
- If the answer's shape changes, the bill's read fails with `ShapeChanged` and the run is partial; nothing is written from a shape the tests have not seen.
