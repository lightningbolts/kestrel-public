# 0500 Bound every web read, and read the slowest ones from indexes

- Date: 2026-12-03
- Task: K-430. Builds on decisions 0279 (members' votes), 0390 (source lines), 0398 and 0399
  (faster public pages and vote lists).

## Context

The owner's rule is that every interaction answers in at most 1 s, 0.5 s preferred. On 2026-12-03
at about 21:00Z production stalled: the home page took 3.8 s, `/dashboards/wa` 23.5 s, and one
request hung for 764 s before it failed. A minute later the same pages answered in 0.33 to 0.85 s.
`pg_stat_statements` for `kestrel_web` (never reset) showed web reads that held the database for
seconds: a legislature's roll call list (mean 1.5 s, max 20.8 s), members' recent casts (mean
5.3 s, max 107 s), a state's newest bills with their last action (mean 365 ms, max 8 s), members
who changed sides on a bill (max 17.2 s), the national week of bill actions (mean 50.8 s), the
vote record page (mean 5.0 s, max 85.5 s), a count of a legislature's votes (mean 13.2 s), and
the hearings list (mean 2.1 s). Production is Supabase Small compute: these reads share one disk
with ingest, and a few slow ones at once stall every page. Only `search.ts` (3 s) and
`textSearch.ts` (5 s) set a `statement_timeout`; every other web read could run for minutes and
hold a pooled connection.

## Decision

1. **A ceiling on every web statement.** `asUser` in `apps/web/lib/db` (the one entry point of
   every web transaction, so also `readPublic`, `inWorkspace`, and `userFor`) sets
   `set_config('statement_timeout', '2s', true)` (5 s until K-440) in the same round trip as `app.user_id`. It is
   local to the transaction (rule 15) and ends with it, on commit and rollback. A read that passes
   it fails with SQLSTATE 57014, which the page's loader throws to the route's error boundary, and
   the helper rolls back, so the pooled connection is clean for the next request. The ceiling was
   5 s at first, not 2 s: on review (2026-12-03) production's `pg_stat_statements` still showed web
   reads this task does not change with means of 1 to 5 s (the workspace follows count, K-437; a
   bill count by origin chamber; a member's role list; subject counts), which a 2 s ceiling would
   have turned into error pages. K-440 sped those and lowered the ceiling to 2 s, twice the 1 s
   rule (`docs/decisions/0498-web-reads-under-2s.md`). No page needed a longer local timeout: every read below is under 100 ms warm on the
   sample. The two search reads keep their own: `searchAll` (3 s) and `searchBillText` (5 s), each set with
   `set local` after the default.
2. **Source times (`runAsOfSql`).** Every list row's "as of" was
   `max(finished_at) where adapter = A and status = 'succeeded' and (jurisdiction_id = J or
   jurisdiction_id is null)`. Postgres reads that as a walk of `runs_succeeded_finished`
   (adapter, newest first) until a run matches either legislature, a heap page a run, and does it
   for every row. Where the adapter has no succeeded run for that legislature or for none (the
   Open States adapter and Congress, a failing scraper, a federal row), the walk reads every run of
   the adapter: 490 ms and 4,173 buffers for one row on the sample. The MCP tool's version joined
   `ingest.runs` to itself and planned as a sequential scan of every run for each bill (88% of
   `search_bills`' time). Now `runAsOfSql(adapter, jurisdiction)` in `lib/data/public.ts` is the
   `greatest` of two reads, one for the legislature and one for none, each the first entry of a
   new index `runs_succeeded_jurisdiction (adapter, coalesce(jurisdiction_id, ''), finished_at
   desc) where status = 'succeeded'`: 6 buffers. The key is `coalesce(jurisdiction_id, '')` because
   with `jurisdiction_id is null` the planner walked `runs_succeeded_finished` again (measured: 2.3 s
   for the national hearings). No jurisdiction id is `''`. `greatest` skips a null, so the result
   is the same maximum, and null when both are. The hearings list, the week of actions (state and
   national), the floor vote rows, the national newest floor votes, the committee page, and the MCP
   bill search use it. Other files that use the old pattern (`fiscalNotes.ts`, `orders.ts`,
   `bills.ts`'s detail page) are outside this task.
3. **Bill actions by date.** `recentActions` (a legislature's week) and `recentActionsNational`
   (the home page's live fallback when the hourly row is stale, decision 0289) had no index by date:
   the state read probed every bill of the legislature (60,000 probes, 183,425 buffers for New York
   on the sample) and the national read scanned every action. A new partial index
   `bill_actions_acted_on (acted_on) where removed_at is null` lets both read the days they need.
4. **Hearings in a window.** `hearings_upcoming` leads with the legislature, so the home page's
   hearings of every legislature scanned the whole table. A new partial index
   `hearings_starts_at (starts_at) where removed_at is null` reads the window.
5. **Members' recent votes (`recentVotes`).** The pick of each member's newest roll calls in each
   chamber now selects only index columns (the roll call's date, time, and id, and the member's
   cast), so both sides are index-only: `votes_chamber_roll_calls` and `vote_casts_person_lookup`.
   The old pick also selected the motion, result, and position, so when the planner matched all the
   member's casts against all the chamber's roll calls (as it did on the sample for a current and a
   former member alike) it read a heap page for every cast and every roll call. The motion, the
   result, and the position are now read for the picked rows only.
6. **Members who changed sides (`changedSides`, `whoCouldOffer`).** Each member's party and
   district came from two `core.vote_cast_flags` reads (each could start from all of a
   long-serving member's casts, computed every flag, and could pick a different roll call on a
   tie), and `whoCouldOffer` added two counts. The bill's standing roll calls are now read once
   (`BILL_ROLL_CALLS`), and one lateral read (`lastCastRoleSql`) takes the member's newest cast
   among them, with the role on that date only for a cast missing a stored party or district, as
   `core.cast_roles` gives it. A tie on the day now breaks by time and id; before, it was
   arbitrary. Who is listed still comes from `core.vote_changed_sides`.
7. **The vote record page (`voteRecord`).** The page picked its rows in one step from the
   member's casts and read each one's vote, bill, jurisdiction, and session before sorting, so the
   planner could start from every cast of a career. Now a first CTE finds the session's roll calls
   the member has a cast in from two indexes alone (`votes_session_roll_calls` and the person's
   casts), and the second reads the votes, casts, and bills newest first until the page is full.
8. **Not changed.** The floor vote list (`floorVotePage`) already counts and pages from
   `votes_floor_roll_calls` index-only (decision 0399); its rows now use `runAsOfSql`. The
   `chamber_id in (...)` roll call list and the "count of a legislature's votes" in
   `pg_stat_statements` match the shape `floorVotePage` had before decision 0399 (a chamber
   subquery), and the statistics were never reset; `floorVoteCount`, which still has that shape,
   has no caller. If a count is slow again on production, the next step is a stored count
   (rule 25). `listBills` was already fast (262 buffers for New York's first page).

## Measurements

A local sample built by `apps/web/test/k430-sample.sql` (Postgres 17, `shared_buffers` 128 MB):
52 legislatures, 506,016 bills, 3,036,096 bill actions, 15,274 members, 120,750 votes (two thirds
floor roll calls, the rest committee roll calls) with 9,306,000 casts, 200,000 runs, 151,410
hearings with 605,640 agenda items; 6.7 GB. Times come from `apps/web/test/k430-bench.test.ts`
calling each page's function on one connection: "cold" is the first call after every shared buffer
of the database is evicted (`pg_buffercache_evict`; the operating system's cache stays warm, so a
production cold read is slower), "warm" the median of the next five. Buffers are shared buffers hit
or read by the slowest statement under `explain (analyze, buffers)`. "Before" is `origin/main`
(19cff8cd) without the three indexes; "after" is this branch. Eight sibling sessions shared the
machine, so a cold time moves by tens of ms between runs.

| Read (page) | Parameters | Before cold / warm (ms) | After cold / warm (ms) | Buffers before → after |
| --- | --- | --- | --- | --- |
| `floorVotePage` (`/votes?state=us`) | both chambers, page 1 | 70.1 / 7.2 | 53.0 / 6.3 | 1,582 → 1,732 |
| `floorVotePage` | U.S. House, page 21 | 19.6 / 5.0 | 20.5 / 7.6 | 1,328 → 1,478 |
| `floorVotePage` | California, page 1 | 28.4 / 4.8 | 30.2 / 6.3 | 1,336 → 1,486 |
| `recentVotes` (member page) | current U.S. House member, 15 | 321.7 / 8.4 | 25.6 / 4.3 | 5,867 → 490 |
| `recentVotes` | former U.S. House member, 15 | 255.7 / 7.5 | 9.9 / 5.3 | 5,358 → 466 |
| `recentVotes` (`/reps`) | three California members, 3 | 5.1 / 1.0 | 47.0 / 5.2 | 129 → 637 |
| MCP `search_bills` | "water", New York | 251.4 / 220.6 | 31.8 / 10.8 | 29,041 → 941 |
| MCP `search_bills` | "housing", every state | 351.7 / 245.6 | 168.3 / 46.9 | 34,435 → 6,335 |
| `changedSides` (vote page) | a U.S. House bill, 351 members | 57.1 / 18.6 | 85.9 / 17.3 | 25,984 → 19,036 |
| `whoCouldOffer` (drafts) | the same bill | 20.2 / 9.0 | 23.4 / 10.2 | 10,046 → 9,670 |
| `recentActionsNational` (home) | the week to 2026-12-02 | 152.4 / 66.7 | 32.1 / 3.1 | 69,532 → 4,512 |
| `recentActions` (legislature home) | New York | 96.4 / 45.3 | 5.4 / 3.0 | 183,425 → 2,580 |
| `recentFloorVotesNational` (home) | 8 | 16.5 / 3.4 | 11.0 / 3.5 | |
| `floorVoteCountNational` (home) | | 18.4 / 11.1 | 16.8 / 10.4 | 3,279 → 3,279 |
| `voteRecord` (member page) | current member, all | 223.4 / 9.9 | 10.6 / 7.6 | |
| `voteRecord` | former member, Nay | 270.2 / 15.0 | 16.7 / 6.7 | 13,217 → 1,458 |
| `upcomingHearings` (home) | every legislature, 7 days | 124.0 / 30.1 | 106.2 / 22.5 | 17,485 → 19,107 |
| `upcomingHearings` (`/hearings`) | New York, one week | 2.6 / 1.4 | 2.3 / 1.6 | 269 → 269 |

Every read is under 100 ms warm and 300 ms cold on the sample. The plans, before and after:

- **Source time, one row**, U.S. legislature, Open States adapter (no run of its own): before,
  Index Scan using `runs_succeeded_finished`, 150,000 runs read and dropped, 4,173 buffers,
  490 ms; after, two Index Scans using `runs_succeeded_jurisdiction`, 6 buffers, under 0.1 ms.
  On the sample the runs of the 51 states alternate, so the old walk usually matched within about
  50 runs and the list rows above cost about the same before and after (the floor list's two
  reads a row add about 150 buffers). The old walk's cost grew with the time since the
  legislature's last run of that adapter; the new read's does not.
- **MCP search**: before, a Seq Scan on `ingest.runs` (191,305 rows) for each of the 10 bills;
  after, the run by its key and two index reads a bill.
- **Recent votes**: before, Bitmap Heap Scan on `vote_casts` (4,831 heap blocks for the member's
  5,966 casts) hash-joined to an Index Scan of `votes_chamber_date` (831 buffers); after, Index
  Only Scan of `vote_casts_person_lookup` (101 buffers) hash-joined to Index Only Scan of
  `votes_chamber_roll_calls` (185 buffers). For the three California members (the `/reps` case)
  the old plan walked the chamber's roll calls newest first and stopped at three, 129 buffers; the
  new one reads each chamber's index whole, 637 buffers, still 5 ms. It is the plan that bounds a
  former or long-serving member, so the trade stands.
- **Week of actions**: before, Seq Scan on `bill_actions` (64,979 buffers read) for the national
  list and 60,000 index probes of `bill_actions_bill_date` for New York; after, Index Scan
  Backward on `bill_actions_acted_on` (428 buffers for New York's window), then the bills.
- **Vote record**: before, Bitmap Heap Scan on `vote_casts` for every cast of the member (4,400
  buffers) and an Index Scan of `votes_pkey` for each (8,308), with the bills joined for all 2,077
  before the sort; after, a Hash Join of Index Only Scans of `vote_casts_person_lookup` (73
  buffers) and `votes_session_roll_calls` (52), then 41 rows read in order (953 buffers).
- **Changed sides**: before, two subplans of `vote_cast_flags` a member, each probing
  `person_roles` for every cast; after, the bill's 6 roll calls once and one cast probe each per
  member. The rest is the `vote_changed_sides` view itself (8,131 buffers), unchanged.
- **National hearings**: before, a Parallel Seq Scan of `hearings` (3,985 buffers); after, Index
  Scan of `hearings_starts_at`. The agenda items (9,300 buffers for 300 hearings) are unchanged.

The indexes on the sample: `runs_succeeded_jurisdiction` 9 MB, `bill_actions_acted_on` 21 MB,
`hearings_starts_at` 1 MB. On production each build holds a share lock on its table (ingest waits,
reads do not) and has a 15 minute lock wait and a 30 minute ceiling, as decision 0063 asks.

## Consequence

- A web read that needs more than 2 s (5 s before K-440) now fails instead of answering late. A new read that
  legitimately needs longer sets its own `set local statement_timeout` after the helper's, as
  `searchAll` and `searchBillText` do, and says why in a decision.
- A new list row's source time uses `runAsOfSql`, not the `or jurisdiction_id is null` form.
- `test/k430-same-results.test.ts` keeps the old statements and compares them with the new code on
  a seeded legislature; `test/k430-statement-timeout.test.ts` checks the ceiling and that a timed
  out read leaves the pooled connection clean. `test/k430-bench.test.ts` runs only with
  `K430_BENCH_URL` set.
