# 0152: Senate floor hints from the Periodical Press Gallery, and how the official record settles them

- Task: K-151 (the hint part)
- Date: 2026-11-26
- Builds on: decision 0151 (section 2, the US Senate row), 0150 (the fast adapter framework),
  0149 (section 1), 0014 (source precedence)
- Owner's approval: "Do the press gallery log then" (2026-11-26), relayed by the lead session,
  with the conditions in the Decision below

## Context

The official record of a Senate floor vote reaches Kestrel late. BILLSTATUS carries it after a
GPO batch, often the next day. The LIS floor activity file is posted the next morning (the LIS
part of K-151, still to build). The Senate Periodical Press Gallery logs each result within
minutes on `periodicalpress.senate.gov`, a WordPress site with an open JSON API
(`/wp-json/wp/v2/posts`, category 37 `floor-logs`, one post per session day, edited all day). Its
robots.txt allows everything. It needs no key, and it costs nothing.

The log is not the official record. The owner approved alerting on it on these conditions:

- An alert from a hint says it comes from the Senate Periodical Press Gallery and is not yet the
  official record (AGENTS.md section 8: every panel shows its source).
- When LIS or BILLSTATUS later carries the same action, it confirms the hint with no second alert.
  When the official action differs, it corrects the hint and sends one correction.
- The House floor (K-106) settles its rows the same way, so both chambers work alike.
- The fixtures are real posts with tallies, and a test shows that a post edited after first
  publication (a changed `modified_gmt`) does not alert twice.

Rule 8's `action_hash` cannot match a gallery line to its official action. The wording differs
("Passed, 62-33: Passage of Cal. #453, H.R.2347, ..." against "Passed Senate with an amendment by
Yea-Nay Vote. 62 - 33."). So a hint can never be a `core.bill_actions` row that BILLSTATUS
later reuses.

## Decision

1. **A new table, `core.early_actions`** (migration 0029, `schema.sql`), holds one row per bill,
   chamber, day, kind of vote, and source. The kinds of vote are `final` (passage or adoption),
   `cloture`, `cloture_proceed`, and `proceed`. Each row stores whether the motion prevailed, the
   tally when there was one, the source's own line, and the post id. It also stores a `status`
   (`pending`, `confirmed`, or `corrected`), an `announced` flag, and the official action that
   settled it. The normalizer writes it (rule 2). A hint is never a `core.bill_actions` row, so
   the bill page's action list shows only the official record.

2. **What becomes a hint.** A log line becomes a hint only when it names an outcome, names a
   bill Kestrel holds, and is a vote on the bill itself. These lines are skipped: votes on
   amendments, motions to waive, table, discharge, commit or concur, points of order, nominations
   and the Executive Calendar, and anything about what the Senate will do later. Unanimous
   consent and voice vote passages, alone or in a block, are hints with no tally. A bill Kestrel
   does not hold is counted and skipped; the official record brings it with its own alert. The
   day is the post's own date in the site's local time, which is Eastern (rule 7). The Congress
   number comes from that day.

3. **One alert per hint.** A new hint writes one `action.added` event through
   `core.record_event()`. Its dedupe key is
   `early:<source>:<day>:<kind>:<yes|no>` for that bill. Its payload has `official: false`,
   `source_label` "Senate Periodical Press Gallery", `note` "Not yet the official record", the
   line, the chamber, and the tally. The email, the Slack message, and the activity feed print the
   source and "not yet the official record" after the line.

   An edited post is read again in full, because its `modified_gmt` moved. A line already sent
   updates its row silently, with a new tally or new wording and no event. Only a line that is
   new to the post alerts. While a hint is still pending, a flipped outcome alerts once under the
   new key. That is the gallery correcting itself.

4. **The official record settles the hint**, in `pipeline/early.py`, for every chamber.
   Before a commit records its events, `settle` reads each official `action.added` on a floor
   chamber with `floor_kind`. `floor_kind` reads the official wording, for example "Cloture on the
   motion to proceed to the measure invoked", "Motion to proceed to consideration of measure
   agreed to", or "Passed Senate" and its LOC twin. It then looks for a hint with the same bill,
   chamber, day, and kind:
   - **Same outcome, and the same tally where both give one.** The hint is `confirmed`, and the
     official `action.added` is dropped. BILLSTATUS writes two rows for a passage (the Senate row
     and the "Passed/agreed to in Senate" LOC row). Both match, so both are dropped.
   - **A different outcome or tally.** The hint is `corrected`, and the official event becomes
     one correction. Its dedupe key is `early-correction:<hint id>`, and its payload carries
     `corrects` with the hint's source and line. The alert reads "Correction: <official text>
     (official record; the Senate Periodical Press Gallery had reported: <line>)". The second
     official row of the same passage sends nothing.
   - **No alert ever went out for the hint** (`announced` false: a backfill run wrote it). The
     official event passes as usual and the hint is still settled.
   - **The official action came first.** A later hint is stored already settled and writes no
     event.

   `stage.changed`, `vote.recorded`, and every other event still come only from the official
   record. A hint never moves a bill's stage. A user whose rule follows stages gets the stage
   change once, when the record shows it.

5. **The runner** (`adapters/us_senate_press/live.py`):
   - Every 5 minutes it reads one list: the two floor logs edited last, with their content.
   - It stores the list raw before parsing (rule 3), and only when the list's bytes changed. A
     quiet poll writes only the run log (rule 4).
   - It reparses each post whose `modified_gmt` moved since the cursor.
   - The first run is a silent backfill: it writes rows, and no events (rule 5).
   - It sends the rule 13 User-Agent, at most 1 request per second.

   It is registered in `fast/registry.py` with `primary=False`, because a hint source owns no
   bills and is never a primary source. Its freshness target is 5 minutes in session
   (`ingest.freshness_targets`, spec section 5). Its cron line is in `infra/cron/crontab`
   commented out, because a merge to `main` installs that file on the worker. The owner turns it
   on.

6. **Fixtures.** Four real posts (the H.R. 2347 cloture, motion to proceed, cloture, and passage
   days of November 2026) and one real list are recorded once. The test for a post edited after
   publication uses the November 19 post cut before its H.R. 2347 line, with `modified_gmt` set
   back to its `date_gmt`. The site keeps no public revisions, so the README says this file was
   made from the recorded post, not recorded. The confirm and correct tests use the existing
   H.R. 2347 BILLSTATUS fixture, which holds the official record of the same four votes.

7. **Backup source.** The Daily Press gallery (`dailypress.senate.gov/wp-json`) runs the same
   WordPress API. It is the backup if the Periodical Press feed stops. It is not built.

## Consequences

- A Senate floor result on a bill Kestrel holds can reach an alert within about 5 minutes of the
  gallery's post, instead of the next day. The alert says plainly that it is not the official
  record.
- Every hint is confirmed or corrected once the official record arrives. A hint the record never
  carries, for example a line the gallery deleted, stays `pending`. Nothing marks it yet; that is
  a follow-up for the health page.
- Two votes of the same kind on one bill on one day share a row. The later line wins, and the
  official record settles them as one. This is rare on the Senate floor.
- K-106 reuses `core.early_actions`, `record_hint`, and `settle`. It adds the House's wording to
  `floor_kind`, for example "On passage Passed by the Yeas and Nays", and a `SOURCE_LABELS` entry
  for its source. The LIS part of K-151 is official, so it writes `core.bill_actions` as usual,
  and its actions settle hints just as BILLSTATUS's do.
- Migration 0029 follows 0028 (K-103).
- Nobody wrote to the gallery. The owner sends any email (Periodicals@saa.senate.gov).
