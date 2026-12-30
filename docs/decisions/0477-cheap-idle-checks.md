# 0477 Between sessions, the request-heavy legislatures run a cheap check every few minutes

- Date: 2026-12-03
- Task: K-419
- Builds on: decision 0461 (the idle pace), 0303 (health targets), 0368 (incremental adapters),
  0388 (the slot limiter)

## Context

Decision 0461 gave most fast adapters a 5-minute idle pace between sessions. It kept nine of them
once a day, because their idle start ran a full sweep or a sweep sized by session. On 2026-12-03
the Washington hearings page said "As of Dec 2, 4:11 PM" thirteen hours later. The owner wants
every "As of" time within about 5 minutes.

## Decision

Each of the nine splits its idle start in two:

- a **cheap check**, run at every idle start. It reads the source's change signal, and hearings
  where the adapter carries them;
- the **sweep**. It runs only for what the check shows changed, plus once a local day (a day key
  in the cursor, as Alabama's `full_on`).

The target for an idle start that finds nothing new is at most about 6 requests and 30 seconds.
In session nothing changes. A check that finds nothing stores no payload and writes no bill row
or event: an unchanged payload is not stored again (its bytes or SHA-256 match the cursor's, or
the server answers 304). The run log is the only row (rule 4). Backfill is unchanged (rule 5).

Requests a day are counted per host from idle starts. A 2-minute cron runs a 5-minute pace every
6 minutes (decision 0461), so that is 240 starts a day, 288 for a 5-minute cron and 96 for a
15-minute one. The daily sweep is added once.

| Source | Cheap check (unchanged start) | Requests, seconds | Sweep, now | Pace | Requests a day to the host |
| --- | --- | --- | --- | --- | --- |
| wa-wslws | GetLegislativeStatusChangesByDateRange, GetLegislationIntroducedSince, GetCommitteeMeetings for 3 weeks (the hearings; an agenda is read only for a meeting that changed) | 3, about 5 | roster (about 40) and committee reports, once a Pacific day (`daily_on`, unchanged); bills only when a feed shows a new line | 5 min | about 760 |
| co-leg | search page 1 sorted by last action | 1, about 12 | the 50-bill sweep once a Mountain day (`swept_on`) | 5 min | about 290 |
| nm-nmlegis | search form, one Legislation Listing postback and two folder listings per tracked year | 4 to 7, about 10 | the 50-page rotation once a Mountain day (`rotated_on`) | 15 min (cron) | about 730 |
| ny-nysenate | one page of the Open Legislation update feed (stored only when its bytes change, `feed_sha`) | 1, about 2 | the 300-bill sweep and the retries once a New York day (`swept_on`) | 5 min | about 540 |
| ms-billstatus | conditional GET of each watched session's `allmsrs.xml` | 2, about 2 | the 100-history sweep and the retries once a Central day (`swept_on`) | 5 min | about 580 |
| oh-solar | the legislation list (by `revno`, stored only when its bytes change) and both chambers' calendars and committee meetings | 5, about 8 | retries and the actions sweep once an Eastern day (`swept_on`), with the daily reference reads | 5 min | about 1,300 |
| me-legislature | the Stamp, Rollcall and 14-day lists (stored only when changed) | 3, about 4 | the out-of-session sweep pages once an Eastern day (`swept_on`), with the reference reads | 5 min | about 750 |
| ga-legis | the token and the House and Senate vote lists | 3, about 3 | the 22-page search sweep every 30 minutes (`SWEEP_IDLE`); the 50-bill rotation once an Eastern day (`rotated_on`) | 5 min (sweep 30 min) | about 1,830 |
| ut-legislature | conditional GETs of the due bills (watched, or a recent action), capped at 3 (`IDLE_REQUESTS`); the bill list when due, hourly as before | 0 to 3, at most 30 (10 s Crawl-delay) | the 50-bill sweep once a Mountain day (`swept_on`) | 5 min | at most about 920 |

Notes per adapter:

- **Washington** needed no new code. Its live run already reads only the three change feeds, and
  fetches a bill only for a feed line it has not committed. Most of the 42 requests and 198 seconds
  that 0461 measured were the daily roster, which `daily_on` already keeps once a day.
- **New Mexico** runs at its cron's 15 minutes, which is also its in-session pace. A faster idle
  pace would fail the K-403 cron test and reverse the reason the cadence was chosen.
- **Georgia** has no change list, no conditional GET, and no hearing list that the adapter
  reads. The vote lists are its only cheap signal, so a new roll call shows within 5 minutes. A
  status change waits for the search sweep. Every 30 minutes keeps the host near the 2,000-a-day
  limit (48 x 22 = 1,056 for the sweep). Hourly would be about 1,440. A roll call whose bill is
  not stored yet is now retried at every idle start, from the raw store, with no request. So its
  84-attempt limit runs out in about 7 hours between sessions, as it already did in session.
- **Ohio** reads a list of about 460 KB gzipped at every start: about 132 MB a day. Its session
  row spans the whole two-year General Assembly, so the idle pace applies only in the gap between
  assemblies.
- **Utah** keeps its 261 KB bill list hourly. New or prefiled bills therefore show within an
  hour, and watched bills within 5 minutes. An unchanged list is not stored again (`listing_sha`),
  in session too.

No new endpoint and no new fixture. Each check uses a request the adapter already made. Rules
12 and 13 hold: `PoliteClient` keeps 1 request a second per host, or the site's Crawl-delay.

The registry gives each of the nine the default 5-minute pace, with no `idle_reason`. The
exception is New Mexico: 15 minutes, with the reason "cron starts it every 15 minutes, its
in-session pace". Every cron line already starts its runner at least that often.

### Database slots

Added live slot-seconds an hour. This counts the seconds above plus about 5 seconds of start-up
a start, at 10 starts an hour for a 2-minute cron, 12 for Utah and 4 for New Mexico:

- Washington 100, Colorado 170, New Mexico 60, New York 70, Mississippi 70, Ohio 130, Maine 90,
  Georgia 80 plus two 27-second sweeps (54), Utah 420 (its 30-second worst case): 1,244;
- the daily sweeps, about 2,300 seconds a day across the nine: about 100.

In all, about 1,350 slot-seconds an hour, or 0.4 of a slot. Added to decision 0461's 7,500, that
is about 8,850 of the 25,200 slot-seconds an hour of the 7 live slots, or 35%. It fits.

## Consequence

- Between sessions, the "As of" time of these nine is at most about 6 minutes old (15 minutes for
  New Mexico). Utah's new bills and Georgia's status changes are the exceptions above.
- Decision 0461's follow-up list keeps six adapters once a day: wi-legis, mn-revisor,
  ne-legislature, la-legis, ma-malegislature-bills and nv-nelis.
- The health targets (decision 0303) are unchanged. They still apply only in session.
- Six existing tests (Washington twice, Maine, Colorado, New Mexico, Utah) asserted the
  once-a-day rule: a start hours later is not due. Their not-due starts moved inside the idle
  pace, in their own commits. They pass on the old rule too.
