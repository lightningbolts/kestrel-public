# 0461 Between sessions, every legislature is checked every few minutes

- Date: 2026-12-03
- Task: K-403
- Builds on: decisions 0149 (the fast adapter framework), 0303 (health targets), 0310 (runs give
  their slot back), 0343, 0366 (continuous pollers), 0368 (incremental adapters), 0388 (the
  slot limiter)

## Context

The owner wants every "As of" time on the site within about 5 minutes where possible. On
2026-12-03 at 08:46Z the newest good live run of most state adapters was 5 to 21 hours old. They
were not failing. `fast.live.is_due` ran an adapter at every cron start only while a dated
session covered today (or while it was prefiling) and otherwise once a day (`DAILY - SLACK`).
Most legislatures are between sessions in December, so the site showed the time of that daily
check.

Every once-a-day gate was looked for:

- `fast.live.is_due`: called by all 53 fast adapters in `fast/registry.py`, once each (Washington
  and Maine through their own `is_due` wrappers). This is the gate this decision changes.
- Day-keyed gates inside adapters (Alabama `full_on`, Illinois `full_on`, Michigan `swept_on`,
  Ohio `daily_on`, Mississippi `daily_on`, Maine's reference reads, Massachusetts `list_on`,
  Montana's reference lists and `SWEEP_EVERY`, Georgia `SESSIONS_EVERY`, California's weekly
  full dump). Each limits its own heavy part to once a day (or week) whatever the start pace.
  They stay as they are, so these adapters now split a cheap check (every idle start) from a
  daily sweep without a code change.
- Sweeps sized by session, not by day (`SWEEP_OUT_OF_SESSION` in New York, Mississippi and
  Utah, `SWEEP_DAILY` in Nebraska, `ROTATION_IDLE` in Minnesota, `ROTATE_OUT_OF_SESSION` in
  Georgia, Maine's sweep pages). They assumed one run a day out of session. At a 5-minute pace
  the sweep would run on every start, so these adapters stay once a day (below).
- Rhode Island already sizes its sweep by the time since its last run (`sweep_size`), so a
  5-minute gap costs 2 settled days, not every listed day.
- Cron (`infra/cron/crontab`): the daily lines for executive orders (`orders`), Washington fiscal
  notes (`fiscal.live`), Washington PDC lobbying (`lobbying.live`) and the Texas, Utah, Wyoming
  and Maine fiscal notes (`fiscal.states_live`). They are not fast adapters and have no
  `is_due`; cron is their gate.
- The vote runners that are not fast adapters (`ar_arkleg.live`, `ma_malegislature.live`,
  `mn_legislature.live`, `nj_njleg.live`, `vt_legislature.live`) run on their own cron cadence in
  and out of session and read an ended session once a day (decision 0368). An ended session's
  roll calls do not change, so they are left alone.
- The archbox `kc-*` timers are not in the repo. They mirror the cron table, and this decision
  changes no cron cadence, so they need no change.

Measured cost of one out-of-session live start (production, last 3 days, mean requests and
seconds) is in the task brief and in the tables below. For the adapters with no measurement
(about 25), the cost was read from the code.

## Decision

1. **An idle pace per adapter.** Each `FastAdapter` has `idle_every`, default 5 minutes
   (`registry.IDLE`, the same value as `fast.live.IDLE`). Out of session, `fast.live.is_due`
   is true once `idle_every` has passed since the last check. In session, with no cursor, with
   an open backfill, or with no `checked_at`, it is true at every start, as before. Each runner
   passes `idle_every=idle_every("<source>")` from the registry. `is_due` with no pace keeps
   once a day, so a caller outside the registry is unchanged, and a source not in the registry
   gets once a day from `registry.idle_every`.
2. **Slack is a tenth of the pace, at most 30 minutes.** Once a day keeps its 30 minutes
   (23 h 30 m). A 5-minute pace takes a start 4 m 30 s after the last check. A 5-minute cron then
   never skips a start that came a few seconds early. A 2-minute cron runs the adapter every 6
   minutes, so no adapter runs more than 288 times a day.
3. **A slower pace says why.** An entry whose `idle_every` is not 5 minutes has `idle_reason`,
   and a test fails without one. There are two kinds:
   - **Cron is slower than 5 minutes.** The idle pace equals the cron cadence, which is also the
     adapter's in-session pace. Running an adapter faster between sessions than in session would
     reverse the reason the cadence was chosen. No cron line changed.
   - **Once a day (the follow-up list).** The idle start is a full sweep, or the run adds a sweep
     sized by session, with no cheap check to run alone (over about 60 requests or 3 minutes).
4. **Cron must start each runner at least as often as its pace.** A test reads
   `infra/cron/crontab` and checks, for every adapter whose pace is under a day, that the longest
   wait between two cron starts is no longer than `idle_every`. Every line already meets it, so
   no cadence changed. No command changed.
5. **The health targets (decision 0303) are unchanged.** `in_session_only` still holds for every
   adapter, so a target still applies only in session.

### At 5 minutes (the default)

Measured adapters: cost of one start, and the added requests a day to the host at most (cost x
288; a 2-minute cron gives 240). The measured cost is a daily start, which carries a whole day's
changes, so most 5-minute starts cost less.

| Source | Requests, seconds a start | Requests a day to the host, at most |
| --- | --- | --- |
| md-mgaleg | 1, 2 | 288 |
| ok-okhouse | 1, 2 | 288 |
| ak-basis | 2, 6 | 576 |
| in-iga | 3, 5 | 864 |
| nd-legis | 3, 5 | 864 |
| hi-capitol | 6, 11 | 1,728 |
| or-olis | 8, 10 | 2,304 |
| ia-legis | 8, 9 | 2,304 |
| ks-kslegislature | 10, 26 | 2,880 |
| wy-wyoleg | 10, 22 | 2,880 |
| de-legis | 12, 18 | 3,456 |
| ar-arkleg-bills | 13, 26 | 3,744 |
| va-lis | 16, 21 | 4,608 |
| sc-statehouse | 18, 26 | 5,184 |
| nc-ncleg | 28, 41 | 8,064 |
| sd-legislature | 37, 46 | 10,656 |
| id-legislature | 53, 97 | 15,264 |

From the code (no measurement): al-alison (the change list since yesterday and the agenda,
about 3; the sweep back to the session's start stays once a Central day through `full_on`),
pa-palegis (one HEAD of the export stamp), pa-palegis-votes (3 RSS reads), mi-legislature (one
conditional GET of `billupdate.xml`; its full sweep queue stays daily through `swept_on`),
mt-legmt (2, at a 10-second Crawl-delay; its sweep stays daily), mo-legislature (2 Senate lists
and up to 3 conditional House lists, about 5), nh-gencourt (2 to 3 conditional GETs at an
11-second Crawl-delay), pr-sutra (2 to 5), ri-rilegislature (2 day lists, today and yesterday,
2 settled days and 2 conditional text indexes, about 8), us-senate-press (1), us-house-floor (1
to 3), us-schedules (about 26, its House feeds each read at most every 15 minutes). At most
about 8 x 288 = 2,300 requests a day to one state host, and about 7,500 to `docs.house.gov` for
us-schedules. A dated session of Congress covers today, so the federal adapters already ran at
every start and gain nothing now; the pace matters only between Congresses.

Rule 12 still holds: `PoliteClient` keeps 1 request per second per host (or the site's
Crawl-delay) and reads `robots.txt`, whatever the start pace. Each host above already took this
load at every start while its legislature sat, so between sessions it gets no more than it does
in session.

### At the cron's own pace

| Source | Cron | Idle pace | Requests, seconds a start | Requests a day at most |
| --- | --- | --- | --- | --- |
| fl-flhouse | every 10 minutes | 10 minutes | 7, 20 | 1,008 |
| tx-tlo | every 10 minutes | 10 minutes | a few FTP listings and MDTMs | about 600 |
| vt-legislature-milestones | every 10 minutes | 10 minutes | 2 conditional GETs (30 s Crawl-delay) | 288 |
| ky-lrc | every 15 minutes | 15 minutes | 14, 19 | 1,344 |
| il-ilga | every 15 minutes | 15 minutes | 2 conditional GETs, then queued pages | about 200 |
| us-senate-floor | every 15 minutes | 15 minutes | 4 conditional GETs | 384 |
| ct-cga | at :05 and :15 | 1 hour | 21, 53 | 504 |
| nj-njleg-bills | hourly | 1 hour | 1 to 2 conditional GETs | 48 |
| ca-leginfo | hourly | 1 hour | 6 conditional GETs | 144 |

### Once a day: the follow-up list

| Source | Why (measured, or read from the code) | What would let it run every 5 minutes |
| --- | --- | --- |
| wi-legis | a full sweep: 2,760 requests, 51 minutes | a cheap change check before the sweep |
| mn-revisor | a 600-bill sweep: 603 requests, 11 minutes | keep the journal check every start; size `ROTATION_IDLE` by day |
| ne-legislature | a 400-bill sweep: 404 requests, 23 minutes | keep the 4 lists every start; size `SWEEP_DAILY` by day |
| la-legis | a 270-request rotation every run, 5 minutes | keep the conditional PDFs every start; rotate by day |
| ma-malegislature-bills | 105 requests, 2 minutes; no change list | a change list or a day-sized rotation |
| co-leg | 64 requests, 785 seconds | its search sorted by last action costs 1 request when unchanged; measure a 5-minute start first |
| nm-nmlegis | 69 requests, 90 seconds | a change check on the Legislation Listing |
| wa-wslws | 42 requests, 198 seconds | split the change list from the daily reads; first on the list, as Washington is the main state |
| nv-nelis | every bill overview, about 1,200 requests | a change check |
| ga-legis | about 22 search pages and a 50-bill rotation, about 75 requests; no conditional GET | rotate by day |
| ny-nysenate | the update feed is cheap; the run adds a 300-bill sweep sized by session | size `SWEEP_OUT_OF_SESSION` by day |
| ms-billstatus | the change list is cheap; the run adds a 100-bill sweep sized by session | size `SWEEP_OUT_OF_SESSION` by day |
| ut-legislature | a 50-bill sweep sized by session at a 10-second Crawl-delay, about 10 minutes | size `SWEEP_OUT_OF_SESSION` by day |
| me-legislature | the change lists are cheap; the run adds 40 sweep pages of 100 bills | size the sweep by day |
| oh-solar | a 6 MB legislation list with no validators, and up to 60 action reads | a conditional read of the list, or an hourly pace |

Rhode Island appears in the brief's list of full sweeps, but its 95 requests are the cost after
a day's gap. Its `sweep_size` reads a share of the listed days equal to the share of a day since
the last run, at least 2, so it runs at 5 minutes.

The jobs that are not fast adapters also stay once a day: executive orders (`orders`), the
Washington fiscal notes (`fiscal.live`), PDC lobbying (`lobbying.live`), and the Texas, Utah,
Wyoming and Maine fiscal notes (`fiscal.states_live`). Each start takes minutes of database work
(the brief's measurement), most of it relinking or rechecking every row, not reading changes. A
5-minute cadence would hold a slot nearly all the time for each. The follow-up is to skip that
work when the source's cheap read (the Federal Register list, OFM's package list, Socrata rows
changed since the last run) finds nothing new, then raise their cron cadence.

### Database slots

`kc-slot` gives live runs 7 slots in production (25,200 slot-seconds an hour; `slot.sh`
defaults to 20). Extra slot-seconds an hour from this decision, from the seconds above:

- the 17 measured adapters at 5 minutes: 373 seconds a round x 12 rounds = 4,476;
- fl-flhouse 20 x 6, ky-lrc 19 x 4 and ct-cga 53 x 1 = 249;
- the 9 state adapters at 5 minutes read from the code (al, pa, pa-votes, mi, mt, mo, nh, pr,
  ri), at a generous 20 seconds a start: 20 x 9 x 12 = 2,160;
- tx-tlo, il-ilga, vt-legislature-milestones, nj-njleg-bills and ca-leginfo at their cron pace,
  about 600 (Vermont's 30-second Crawl-delay is most of it).

In all about 7,500 slot-seconds an hour, about 2.1 slots on average, or 30% of the 7 live slots.
The once-a-day starts these replace were about 1/288 of that. A start that is not due already
held a slot for its few seconds of start-up and is unchanged. It fits, so no pace was raised for
slots.

## Consequence

- Between sessions, the "As of" time of 29 of the 53 fast adapters is at most 5 minutes old
  (6 with a 2-minute cron), or their cron cadence (10 minutes to 1 hour) for 9 of them. 15 stay
  once a day until the follow-up list is done. Each of those adds its own pace in its
  registry entry and moves off the list.
- A new fast adapter runs every 5 minutes between sessions unless its entry gives a slower
  pace and a reason. Its cron line must start it at least that often, or the K-403 test fails.
- In session nothing changes.
