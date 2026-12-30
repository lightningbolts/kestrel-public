# 0478 Between sessions, the full-sweep legislatures run a cheap check every few minutes

- Date: 2026-12-03
- Task: K-420
- Builds on: decision 0461 (the idle pace), 0477 (cheap idle checks, K-419), 0303 (health
  targets), 0368 (incremental adapters), 0388 (the slot limiter)

## Context

Decision 0461 kept six fast adapters once a day between sessions, because each idle start was a
full sweep: wi-legis (2,760 requests, 51 minutes), mn-revisor (603, 11 minutes), ne-legislature
(404, 23 minutes), la-legis (270, 5 minutes), ma-malegislature-bills (105, 2 minutes) and
nv-nelis (about 1,200). Decision 0477 left them as its follow-up list. The owner wants every
"As of" time within about 5 minutes.

## Decision

As in decision 0477, each of the six splits its out-of-session live start in two:

- a **cheap check**, run at every idle start. It reads the source's change signal, and hearings
  or agendas where the adapter carries them;
- the **sweep**. It runs only for what the check shows changed, and in full on the first live
  start of each local day (`swept_on` in the cursor). Retries of failed bills wait for that
  start between sessions (`retries_waiting`).

In session, in backfill and while prefiling, every adapter does what it did before. A check that
finds nothing stores no payload and writes no bill row or event: a payload whose SHA-256 matches
the cursor's is not stored again, and a conditional GET answers 304. The run log is the only row
(rule 4). Backfill is unchanged (rule 5). No new endpoint and no new fixture: every check uses a
request the adapter already made. Rules 12 and 13 hold through `PoliteClient` (1 request a second
per host, or the site's Crawl-delay).

Starts a day: a 5-minute pace on a 5-minute cron is 288 starts, on a 2-minute cron 240 (decision
0461), and a 15-minute pace 96. The daily sweep is the old once-a-day start, so it adds nothing.

| Source | Cheap check (unchanged start) | Requests, seconds | Sweep, now | Pace | Requests a day to the host from idle starts |
| --- | --- | --- | --- | --- | --- |
| wi-legis | the two vote lists, the two calendar lists (and a calendar dated today) and the committee schedule for today (the hearings); the six proposal lists every 15 minutes (`LISTING_IDLE`) | 5, about 5 (11, about 11, every third start) | the proposal lists, every listed bill, the retries and every bill on today's calendars and meetings, once a Central day | 5 min | docs.legis.wisconsin.gov 1,728; committeeschedule.legis.wisconsin.gov 288 |
| mn-revisor | the House journal index (stored only when its bytes change, `index_sha`) and a conditional GET of the Senate journal list | 2, about 2 | the retries, the hot rotation and the `ROTATION_IDLE` 600-bill sweep once a Central day | 15 min (cron) | www.house.mn.gov 96; www.mnsenate.gov 96 (mostly 304); api.revisor.mn.gov 0 |
| ne-legislature | the four day lists: today's agenda, today's introduced list, and the journal summaries of today and the previous weekday (stored only when changed) | 4, about 12 (3 s Crawl-delay) | the `SWEEP_DAILY` 400-bill sweep and the retries once a Central day; the agenda bills only when the lists change | 5 min | nebraskalegislature.gov 1,152 |
| la-legis | the conditional daily-action PDFs (none asked for between sessions) and the bill list of each session not yet over (stored only when changed) | 0 to 1 a session, about 2 | every tracked session's list, the retries and the 270-page rotation once a Central day | 5 min | www.legis.la.gov about 288 a session not yet over |
| ma-malegislature-bills | the House and Senate floor calendars and the hearings list (stored only when changed, `pages`); a new hearing's agenda | 3, about 3 | the warm, active and backstop rotations and the retries once an Eastern day, with the `list_on` daily reads | 5 min | malegislature.gov 720 |
| nv-nelis | the two bill trees (stored only when changed); only bills new to a tree are read | 2, about 2 | the walk through every bill Overview once a Pacific day, or while a pass is unfinished | 5 min | www.leg.state.nv.us 576 |

Each adds its daily sweep on top, as before: about 2,760 to Wisconsin, 630 to the Revisor, 400
to Nebraska, 270 to Louisiana, 105 to Massachusetts and 1,200 to Nevada.

Notes per adapter:

- **Wisconsin.** Reading the six proposal lists at every start would put docs.legis at about
  2,900 requests a day, over our 2,000 limit, so they are read every 15 minutes. A status change
  with no roll call, calendar or meeting shows within about 15 minutes; new roll calls,
  calendars and hearings within 5.
- **Minnesota.** Cron starts the runner every 15 minutes, its in-session pace, so the idle pace
  is the same 15 minutes (as with New Mexico in decision 0477). The House index sends no
  validators, so it is fetched each start (about 200 KB) and compared by hash. Before this, an
  unchanged copy was stored again at every start.
- **Nebraska.** The adapter reads no committee hearing list. The floor agenda is in the check.
- **Louisiana.** The adapter reads no hearing list. A closed session's list is read only by the
  daily sweep. The check assumes the search page's bytes are stable for a plain GET, as the
  in-session code already does; if not, the page is stored again, and nothing else is written.
- **Massachusetts.** A floor calendar's bills are read at every start on a day the branch sits,
  formal or informal, as in session. On such a day a long calendar can take the host past 2,000
  requests. This is the in-session rule unchanged. The two-year General Court's dated session
  keeps Massachusetts in session except in the gap between courts, so the idle pace rarely
  applies.
- **Nevada.** NELIS has no change list, no dated list and no validators. The bill trees are its
  only cheap signal. The hearings are on each bill's Overview, so between sessions they come
  with the daily walk. Between sine die and prefiling no bill has a hearing.

Each registry entry gets the 5-minute default with no `idle_reason`, except mn-revisor: 15
minutes, "cron starts it every 15 minutes, its in-session pace". No cron line changed. The
K-403 test that listed four of the six as once a day now checks that they are not.

### Database slots

Added live slot-seconds an hour, the seconds above plus about 5 seconds of start-up a start:
Wisconsin 12 x 12 = 144 (with the 15-minute lists), Minnesota 7 x 4 = 28, Nebraska 17 x 12 =
204, Louisiana 7 x 12 = 84, Massachusetts 8 x 10 = 80, Nevada 7 x 12 = 84. In all about 620,
or 0.2 of a slot. The daily sweeps are the old daily starts and add nothing. Added to decisions
0461 and 0477 (about 8,850), that is about 9,470 of the 25,200 slot-seconds an hour of the 7
live slots, or 38%. It fits.

## Consequence

- Decision 0461's follow-up list is done. Between sessions every fast adapter's "As of" time is
  at most about 6 minutes old, or its cron cadence where that is slower. The exceptions are the
  changes each check does not see, which wait for the daily sweep: Wisconsin's status changes
  (15 minutes), and the changes in Nevada, Louisiana, Minnesota and Nebraska that no list shows.
- The health targets (decision 0303) are unchanged. They still apply only in session.
- Five existing tests (Nevada, Nebraska, Minnesota, Louisiana, and the K-403 list) asserted the
  once-a-day rule. The four adapter tests moved their not-due start inside the idle pace, in
  their own commits, and pass on the old rule too.
