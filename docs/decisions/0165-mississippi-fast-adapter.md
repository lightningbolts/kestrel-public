# 0165 Mississippi fast adapter

- Date: 2026-11-26
- Task: K-124. Builds on decisions 0149 (MS row and section 1), 0150 and 0151.

## Context

On 2026-11-26 the owner approved the decision 0149 order and chose to build every fast adapter
in parallel, so K-124 does not wait for the adapters ranked above it.

Mississippi publishes bill status at `billstatus.ls.state.ms.us`. The source is official, free
and needs no key (rule 1). For each session there is:

- one change list, `<session>/pdf/all_measures/allmsrs.xml`. It names every measure with its
  last action and a link to the measure's history. The regular session's list is about 2 MB.
- one history XML for each measure, `<session>/pdf/history/<T>/<T><nnnn>.xml`, with every
  action, sponsor and version. An action links its roll call PDF in `ACT_VOTE`.

`sessions.htm` links every session's menu (`/<session>/pdf/mainmenu.htm`). The files are
ISO-8859-1. Dates are written `MM/DD` and take the session's year.

We checked the source while recording the fixtures on 2026-11-26 and 2026-11-27:

- **robots.txt** answers 404, so there is no rule beyond the 1 request per second default
  (rule 12).
- **Conditional GET.** The site is IIS behind Cloudflare, and its ETag changes from one request
  to the next. `If-Modified-Since` alone gets a 304. With both validators the server answers 200.
- **A roll call link can answer 404.** The House PDF linked from HB 1653's "04/15 (H) Veto
  Referred To Appropriations A" was still missing in November.
- **Matching Open States.** Open States names Mississippi sessions `2026` and `20261E`, writes
  identifiers like `HB1`, removes the "(H) " or "(S) " mark from each action, and gives the
  Governor's actions no chamber. The adapter does the same, so the two sources hash an action
  the same way (rule 8) and do not repeat it.

## Decision

1. **The adapter is `kestrel_ingest.adapters.ms_billstatus`.** It is the primary source for
   Mississippi (`fast/registry.py`, so `precedence.py` follows). Open States stays the backstop.
2. **Which sessions it watches.** Once a day it reads `sessions.htm` and watches every session
   of the latest year. In 2026 those are the regular session and the first special session.
3. **Polling.**
   - Each list is polled with `If-Modified-Since` only. A quiet poll costs one 304 per session.
   - A changed list is stored raw. Each measure's listed fields get a 16-character digest, which
     is kept in the cursor (about 120 KB for a regular session).
   - Only the measures whose digest changed are read again: their history XML, plus each roll
     call PDF not already in the raw store. A stored PDF is read back from R2 rather than fetched
     again.
4. **Roll calls.**
   - pypdf reads the Yeas, Nays, "Absent or those not voting" and Present lists.
   - Every list must add up to its own "Total--N." line. A roll call that does not add up is
     stored with its totals only and marked `count_failed`, so its alerts wait for review.
   - All 35 recorded PDFs add up.
   - A link that answers 404 is kept in the cursor. It is tried again at most every 10 minutes,
     and dropped 3 days after its action. When it posts, the bill is written again, so the
     roll call is recorded as a new event. This holds for a bill first written by a backfill too.
5. **In session.**
   - Mississippi stores no session dates, so the regular session's dates come from Miss. Const.
     art. 4, sec. 36: it starts on the Tuesday after the first Monday of January, and runs 125
     days in the first year of a term (2024, 2028) and 90 days in other years. This rule gives
     the start dates Open States lists for 2020 to 2024, and its end dates for 2023 to 2025.
   - A special session has no dates.
   - The run counts as in session when `fast.in_session` says so, or when any watched list was
     stamped (`DATETIMELASTCHG`) within the last 3 days. This covers special sessions and a
     regular session that runs late.
   - In session, it polls at every cron start (every 2 minutes). Out of session, it polls once a
     day.
6. **First run.**
   - With no cursor, the run is a backfill in chunks of 25 measures, and it saves its progress
     after each chunk. It writes no events and no deliveries (rule 5).
   - A measure that fails in the backfill is retried later, still as a backfill.
   - A session that first appears in a live run, such as the new year's in January, is written
     live, so its bills alert as new.
7. **Action classes.** These are prefix rules on the text, added beside the Open States
   vocabulary: "Title Suff Do Pass" / "Do Be Adopted" / "Do Advise and Consent" are committee
   passage, "Partially Vetoed" is a line-item veto, "Law w/out Governor's Signature" is
   became-law, "Veto Overridden" / "Veto Sustained" are override passage and failure, and
   "Conference Report Adopted" is concurrence.
8. **Freshness.** The target is 5 minutes in session. It is in `ingest.freshness_targets`
   (migration `k124_ms_fast_target`) and in spec section 5. The cron line runs every 2 minutes
   and stays commented out until the owner says to deploy it.

## Consequence

- In session, a change to a measure's last action reaches `core.bill_events` in the first run
  after the list changes. That is within 2 minutes of the list's update, and it costs about
  3 requests plus one for each changed measure and each new roll call.
- The first backfill reads about 4,130 measures and their roll calls. At 1 request per second
  that takes a few hours.
- A correction to an earlier action that leaves the listed fields alone is not seen until the
  measure next changes. Open States, as the backstop, catches it. A PDF corrected after it was
  stored is not fetched again.
- A measure tabled without a later action (HB 865 of 2026) stays at its last stage, because
  no session end is recorded. Open States does the same.
- Still needs a live run: the 5-minute target during a real session (January 2027), the
  daily `sessions.htm` change when the 2027 session appears, and the backfill's run time on
  the worker.
