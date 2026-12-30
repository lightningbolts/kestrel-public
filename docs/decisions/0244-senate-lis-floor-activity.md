# 0244: Senate floor results from the LIS daily floor activity file, settled by BILLSTATUS

- Task: K-151 (the LIS part)
- Date: 2026-11-27
- Builds on: decision 0153 (House floor results as hints settled by BILLSTATUS), 0152 (Senate
  press gallery hints and `settle`), 0151 (section 2, the US Senate row), 0150 (the fast adapter
  framework), 0149 (section 1)
- Owner's approval: the owner approved the decision 0149 build order on 2026-11-26 and chose to
  build the Phase 5 to 7 tasks in parallel, one session per task, the same day. LIS is the
  Senate's own free, keyless record, so decision 0092 approves it as a source in advance.

## Context

The Secretary of the Senate's Legislative Information System (LIS) posts one XML file per
legislative day at `senate.gov/legislative/LIS/floor_activity/<MM_DD_YYYY>_Senate_Floor.xml`.
Files through 2025 sit in a year folder; from 2026 they sit at the folder root (decision 0151).
Each file lists every measure the Senate acted on that day with one status line per action, the
same wording BILLSTATUS later carries for the Senate's rows (BILLSTATUS adds the Congressional
Record pages, "(CR S5736)"), and the record vote number.

What the recording on 2026-11-27 showed:

- **When it posts.** The day's file appears the next day: at 3:35 to 3:40 AM Eastern for
  November 9 and 18, at 8:32 AM for November 10, at 9:32 AM for November 19, and on Monday at
  9:32 AM for Friday, November 20. A file is sometimes edited later (November 18's was rewritten
  on the 20th). A day with no sitting still gets a file with no actions (Saturday, November 21).
  A day not posted yet redirects to senate.gov's "file not found" page, which answers 200 with
  HTML.
- **Conditional GET.** senate.gov answers its own ETag with a 304 and no body.
- **robots.txt** redirects to the "file not found" page, so there are no rules.
- **`document_prefix` is not the bill type.** S. 3589 carries `SN` and S.Res. 952 `SE`. The
  `docnum` text ("S.Res. 952") is reliable.
- **BILLSTATUS is often as fast.** The decision 0151 audit saw BILLSTATUS beat the LIS file by an
  hour for H.Con.Res. 93. The LIS file is an official cross-check that is sometimes first, not a
  live source.

Decisions 0152 and 0153 expected the LIS part to write `core.bill_actions` rows. The reasons
decision 0153 gave for the House apply here unchanged: BILLSTATUS owns a Congress bill's action
list and marks rows its payload lacks as removed, and rule 8's hash would not match the LIS line
to the BILLSTATUS row ("... Record Vote Number: 270" against "... Record Vote Number: 270. (CR
S5779)"), so the bill page would show each Senate floor step twice and alert twice.

## Decision

1. **An LIS result is a hint in `core.early_actions`, as the House Clerk's are** (decision 0153,
   point 1). BILLSTATUS stays the one writer of a Congress bill's action list. The source is
   `us-senate-floor`. It is the Senate's own record, so `pipeline.early.OFFICIAL_SOURCES` lists it:
   the payload has `official: true`, no "not yet the official record" note, and the alert prints
   "(from the Senate floor activity file)". BILLSTATUS settles it through `settle` with the same
   rules: a confirmation sends nothing, a difference sends exactly one correction, and a result
   BILLSTATUS already holds is stored settled and sends nothing. This replaces the "writes
   `core.bill_actions`" line in the Consequences of decisions 0152 and 0153.

2. **Which lines become hints.** A `document_status_text` on a measure (not a nomination, a
   treaty, or a nested amendment document) whose wording `floor_kind` reads as a result on the
   measure itself: passage or failure, cloture on the measure or on the motion to proceed, and the
   motion to proceed. `floor_kind` gains one Senate wording that LIS and BILLSTATUS share:
   "Submitted in the Senate, considered, and agreed to ..." (a resolution offered and adopted at
   once) is `final`. Procedural lines ("Measure laid before Senate", "Considered by Senate",
   discharges) are skipped; they reach Kestrel from BILLSTATUS as before.

3. **The day of a result** is the file's legislative day (`date_iso_8601`, Eastern, rule 7). The
   file gives no times. In the fixtures BILLSTATUS gives the same dates (the H.R. 2347 passage at
   9:44 PM on November 19 is dated November 19 in both). For a sitting that runs past midnight the
   two may differ by a day; then the hint stays `pending`, as an unmatched gallery hint does
   (decision 0152), and BILLSTATUS alerts as usual. This is not seen in the fixtures.

4. **LIS settles the press gallery's hints.** Decision 0152 let "LIS or BILLSTATUS" settle a
   gallery hint. When a new LIS hint finds a pending gallery hint for the same bill, chamber, day
   and kind of vote on a live run, `record_hint` settles it as `settle` would:
   - same outcome and tally: the gallery's row is `confirmed`, and the LIS hint sends nothing;
   - a difference: the gallery's row is `corrected`, and the LIS hint sends one correction
     (`early-correction:<gallery row id>`, `payload.corrects` naming the gallery);
   - in both cases the LIS row counts as announced, because subscribers have its news, so when
     BILLSTATUS later comes it confirms or corrects the LIS row in turn and never alerts twice.

   A gallery line that arrives after the LIS hint is stored settled against it and sends nothing.
   A gallery row settled by LIS keeps a null `official_action_id`; BILLSTATUS settles only
   pending rows. A backfill run (rule 5) settles no gallery hint and sends nothing; BILLSTATUS
   later settles those hints as before.

5. **The runner** (`adapters/us_senate_floor/live.py`):
   - Cron starts it every 15 minutes, all day. Files have been posted from 3:35 AM to 9:40 AM, so
     a morning-only window (8:30 AM on, as the task first said) would leave the early posts for
     hours. Every start makes one conditional GET of each of the last 4 days' files, never today's
     (not posted until tomorrow); 4 days covers a Friday file posted on Monday. That is at most 4
     requests a start: a 304 for a file already read, or the "file not found" page for a day not
     posted yet (one redirect, counted and not stored).
   - A 304, or a 200 whose bytes match the last read, stores nothing (rule 4). A new or changed
     file is stored raw before it is parsed (rule 3) and read again in full: a result already sent
     updates its row silently, and only a new result, or a flipped outcome on a pending one,
     alerts (decision 0152, point 3).
   - The first run, with no cursor, is a silent backfill (rule 5).
   - It is registered in `fast/registry.py` with `primary=False`, because it owns no bills.
   - It sends the rule 13 User-Agent at 1 request per second, through `PoliteClient`.

6. **Freshness target** (migration `k151_senate_floor`, `schema.sql`, spec section 5): 1 day in
   session, as decision 0151 set. The 15-minute cron puts a posted file's results in
   `core.bill_events` within about 15 minutes of the posting, inside the task's 30 minutes.

7. **Fixtures** (`tests/fixtures/us_senate_floor/`), recorded once on 2026-11-27 on the archbox:
   the files of November 9, 10, 18, 19, 20 and 21, 2026, and the "file not found" page for a day
   not posted yet. They hold the same four H.R. 2347 votes as the press gallery fixtures and the
   recorded BILLSTATUS file, which the confirm, correct, and press settling tests use. The edit
   tests use files made from the November 19 file (the README says which).

## Consequences

- A Senate floor result reaches an alert the morning after the vote when BILLSTATUS has not yet
  carried it. When the press gallery already sent it, LIS confirms it silently or corrects it
  once, hours before BILLSTATUS might.
- Stage changes still come only from BILLSTATUS. A hint never moves a bill's stage.
- Senate procedural floor steps still reach Kestrel only from BILLSTATUS.
- The record vote numbers the file names are parsed (`FloorDay.votes`) but not yet used. The
  Senate vote menu already lists every vote within the hour, so the `us-votes` runner does not
  read them.
- The cron line is committed commented out. It needs the worker (Kestrel-1, offline at the time
  of writing) and the owner's word.
- Nobody contacted the Senate.
