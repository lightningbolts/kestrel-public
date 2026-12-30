# 0809 Bound the hourly members and dashboard reads

K-908, 2026-12-20

## Context

The Supabase Small instance (2 GB RAM) exhausted its disk IO budget. The hourly
members job at :26 and dashboards at :41 each hold a flock, but a single pass
could run for hours. The daily sweep in decision 0689 reached 22.8 million casts
(2.7 GB heap and 7.5 GB indexes). Hawaii counted 24,064 roll calls in 27 batches
in 512.7 seconds, Texas 6,419 in 532.9 seconds and South Carolina 4,269 in 384
seconds. New York and West Virginia timed out.

Eleven days of pg_stat_statements showed these reads.

| Query | Calls | Blocks per call |
| --- | ---: | ---: |
| Member directory | 175 | 100,963 |
| Law counts | 130 | 300,697 |
| Weekly figures | 1,661 | 19,662 |
| Figure variants | 53 and 32 | 142,491 and 168,599 |
| Sponsor existence | 445 | 27,938 |
| Map reasons | 505 | 26,482 |

The directory accounted for 2.1% of reads, law counts 4.7% (2.4 GB per call)
and weeks 3.9%. The dashboard log had 547 failures. Wisconsin's Senate failed
11 times and both Washington chambers seven times. Other repeats included UT,
TX, TN, PR, OK and House delegations in NE and NC. Each retry started over.

## Decision

Section 7 calls for a “nightly job” to refresh dashboard tables, with hourly
updates in session. The job still refreshes current sessions nightly and
processes live changes hourly. Only the check for silent changes to archived
votes rotates weekly. Each nightly pass checks a share of that history, so
the tables refresh nightly without rereading every archived cast.

Keep the event and changed-row rules of decisions 0146, 0373 and 0689 with these changes.

- Nightly, sweep the newest started top-level biennium, Congress or regular session
  and its started children. A special session cannot displace that family. At any level,
  include sessions that have started by the legislature's local today and
  ended no earlier than 30 days ago or have no end date. Only a top-level session of those three kinds that
  has already started supersedes an older missing end date outside the newest family.
  The daily test in test_k708_member_reads changed with this rule in decision
  0809. Its second session ended 20 days ago to exercise the grace period.
  test_rotation covers archived sessions with and without an end date.
  Recount live changes hourly regardless of session age. Keep full_at for the daily
  sweep and record history_at separately.
  Order jurisdictions by ID and assign their zero-based position modulo seven
  to a UTC weekday. Count history once that day. First counts, --all-votes and
  completed backfills or replays still include every session. A partial count
  records the job's change-log start so a replay during the job is seen next time.
- After a failed full count, roll it back and record the failure in ml.vote_history_retries.
  Wait 6 hours, then 12 hours, then 24 hours, then 7 days after each further
  failure to return to a weekly cadence. Continue recent sweeps and live
  counts during the delay. Retry history at expiry even outside the weekly
  slot. Only a successful full count clears the retry. --all-votes bypasses it.
- The directory already uses member_session_votes (K-293). Its all-session
  sponsorship join still needs every standing sponsor and the introduction date
  of the live bill. Use a plain join to bills, aggregate before joining seats,
  and leave the planner settings unchanged for the entire refresh.
- Read eligible IDs once per map score using votes_session_roll_calls
  or bills_session_id_bill_type_base_number_key. Fetch batches of up to 200
  IDs and use primary keys for the complete roll calls or bills. Calculate party majorities before filtering to the district. Merge
  counts before rounding, deduplicate bills across batches and carry their
  action dates into the final sort. Keep the changed-only figure upserts and
  removal of obsolete figures. Probe session sponsors once for missing-score
  reasons. A missed-rate figure already proves a linked current cast.
- Roll back a failed map and keep reporting the failure. Track consecutive failures
  in ml.map_retries and wait 6 hours, then 12 hours, then 24 hours, then 7 days
  after each further failure. An expired retry gets a full count. Explicit
  --all and --maps bypass the delay. A successful commit clears the retry.
- Keep decision 0801's separate law transactions. Read live title section
  counts, session bill links, hearing items and each source's latest successful
  local or global run by index. For undated sessions take each bill's first
  standing action. For weeks probe the live action date range by local bill.
  OFFSET 0 keeps the correlated probes from becoming whole-table joins.

## Consequence

A silent cast correction in an archived session waits until the next successful
weekly slot unless a replay or backfill reaches it sooner. A missed weekday
waits for the next rotation. Failed maps retain their last complete figures.
House delegations still require chamber-wide majorities for the selected session.

Decision 0108 restages last_action_on daily at 11:07 UTC. When a scheduled
action's local date arrives on a dormant bill, the weekly figures can miss
that bill until the next restage. We accept this lag of at most one day.

The weekly query can use bills_jur_stage by jurisdiction and
bill_actions_bill_date by bill and date. Existing bill_sponsors_linked and
statute_bill_links_bill support the per-bill sponsor and law link probes.
These paths may read heap rows but avoid extra indexes on frequently updated tables.

Revision k908_ml_jobs_io contains only ML changes. Its successor
k908b_statute_roots adds the sole core index, statute_nodes_roots. LAW_SQL
sums section counts for live depth-zero titles and finds their latest source
by changed_at. statute_nodes_children orders by parent cite and sort key.
No existing index isolates live roots by jurisdiction in change-time order.
The build holds SHARE until that revision commits. The ten-second lock timeout
limits acquisition and the ten-minute statement timeout bounds the build.
Verify plans, reads and duration on archbox before drawing conclusions about savings.

## Measured before merge

Production `EXPLAIN (ANALYZE, BUFFERS)` on 2026-12-20, existing indexes only:

- Weekly figures, New York's acted-on weeks: the old join read 140,615 blocks
  (a sequential scan of bill_actions); probing every New York bill read 61,483;
  bounding the probes by `bills_last_action` (`last_action_on >= lo or null`)
  read 3,049, with the same 65,464 rows.
- Member directory sponsorships: a lateral, nested-loop probe read 101,560
  blocks in 44 s; the plain join read 58,328 in 11 s, so the plain join stays.
- Any session changed by a live run is recounted in the next hourly pass,
  whatever its age, as before this decision. Only the full recount of unchanged
  archived history is weekly.

`test_k708_member_reads.py` changed with the session rule (its second session
ended within the 30-day grace period); it checks the
same reads and was not loosened.
