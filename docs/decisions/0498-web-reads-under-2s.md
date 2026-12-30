# 0498 Speed the web reads still over a second, and lower the statement ceiling to 2 s

- Date: 2026-12-03
- Task: K-440. Follows decision 0500 (K-430: a ceiling on every web read) and 0495 (K-437:
  workspace speed). Builds on 0278 (stored member activity) and 0279 (members' votes).

## Context

Decision 0500 set the web role's per-statement ceiling at 5 s, not 2 s, because production's
`pg_stat_statements` still showed web reads with means of 1 to 5 s that a 2 s ceiling would turn
into error pages: the people directory's page and count, the national roll-call strip
(`with newest as`), the bill list's counts by origin chamber (national, and one legislature with a
filter, and the capped probe), the subject menu's live counts, the members' vote grid count on
`/reps`, the bill search, `floorVoteCount`, and the vote record's `with page as materialized`
variants. Those statistics are cumulative and were never reset, so some means still carry the
statements as they ran before K-430 was deployed.

Each read was timed on the production-sized local sample (`test/k430-sample.sql`, then
`test/k440-sample.sql`, which adds members' role histories, 12,000 former members of Congress and
200 for each state chamber, districts on two maps with 200-point polygons, bill subjects, stored
bill counts, stale stored bill menus, and the members job's `ml.member_activity` and
`ml.member_session_votes`). `test/k440-bench.test.ts` runs it: "cold" is the first call after every
shared buffer of the database is evicted, "warm" the median of five calls after it, and each
statement is then run under `explain (analyze, buffers)`. "Before" is `origin/main` (1ce02f43)
without this task's indexes; "after" is this branch with them.

## Decision

1. **The directory computes each legislature's local date once** (`lib/data/directory.ts`).
   `sitting()` turned `now()` into the legislature's date for every role row
   (`(now() at time zone j.timezone)::date`, 104,000 conversions), which was most of the count and
   the legislature list. The reads now join
   `(select j.*, <local today> as today from core.jurisdictions j offset 0)` (`offset 0` keeps the
   planner from flattening it back into a per-row expression) and test the role against `j.today`
   (`holdsOn`). Same rule, same dates. The legislature list went from 57 ms to 21 ms, the "current"
   count from 54 ms (3,711 buffers) to 13 ms (2,997 buffers). The count no longer joins
   `core.people` unless the search words need it.
2. **The directory picks the page from narrow sort keys first.** The old page sorted every
   listed row at full width (the people, chamber, district, and activity columns) under a nested
   loop to the districts, so Postgres could not pass the limit down to the sort: for "all" it
   spilled two external merges (5.4 MB and 4.9 MB) and read 147,814 buffers. Now a materialized CTE
   sorts only the role id, the name and sort name, and the one sort's keys (`SORT_KEYS`), takes the
   page, and the outer query joins the page's 50 rows to the wide columns, in the same order (the
   `ORDERS` expressions are unchanged and end in the role id, so ties break the same way). "All"
   now reads 6,416 buffers with no spill.
3. **The members' vote grid starts from the members' casts** (`lib/data/people.ts`, `GRID_FROM`).
   The count and the page scanned every roll call (`Seq Scan on votes`, 80,500 rows, 65,679
   buffers) and kept those in the members' newest sessions. Now the newest session of each
   legislature comes from the members' casts through a new covering index
   `votes_session_of on core.votes (id) include (session_id)` (index-only, no heap fetches), and
   the roll calls are read per session with a lateral subquery (`offset 0`, so it stays an index
   scan per session). Same filter and the same order key; the US count went from 34.8 ms (65,679
   buffers) to 11.9 ms (24,366).
4. **The bill list's counts by origin chamber are index-only** with
   `bills_chamber_session on core.bills (origin_chamber_id, session_id, jurisdiction_id) where
   removed_at is null`. `bills_origin_chamber` (one column) made a count for one legislature or
   session read each bill's heap row (New York's House: 4,071 buffers, 16.9 ms); now 377 buffers,
   2.7 ms, and the national chamber-only count keeps its index-only scan. `bills_origin_chamber`
   stays (K-317's steady-list test names it). An index-only count is only as fast as the
   visibility map is current, so `core.bills` gets the autovacuum thresholds decision 0279 gave
   `core.vote_casts` (insert scale 0.02, vacuum 0.05, analyze 0.02): the normalizer updates bills
   all day, and at the default 20% a large legislature's pages would stay unmarked for hours.
5. **`floorVoteCount` is gone.** No page or test called it (`recentFloorVotes` stays: no page calls
   it, but `test/appointment-votes.test.ts` does).
6. **No change where the read is already in target on the sample:** the national roll-call strip
   (`recentFloorVotesNational`, 21 ms cold / 2.5 ms warm since K-430's indexes), the subject menu's
   live count (`filterMenus` with a stale stored menu: New York 30 / 17 ms, Congress 56 / 40 ms),
   the bill search (`searchAll "water"`, 64 / 56 ms; a bill number, 4 / 1 ms), and every vote
   record variant (6 to 10 ms warm, 20 ms cold at most, with the members job's rows).
7. **The ceiling is 2 s** (`STATEMENT_TIMEOUT` in `lib/db/index.ts`), twice the 1 s rule.
   `searchAll` (3 s) and `searchBillText` (5 s) keep their own local ceilings.

Migration `k440_web_reads` adds the two indexes and the `core.bills` storage settings.

### Times on the sample (ms, cold / warm)

| Read | Before | After |
| --- | --- | --- |
| Directory, current, by name | 198 / 144 | 74 / 51 |
| Directory, page 40 | 198 / 151 | 64 / 53 |
| Directory, Congress | 109 / 80 | 39 / 32 |
| Directory, Congress by district | 88 / 81 | 40 / 32 |
| Directory, Congress, former | 174 / 133 | 89 / 77 |
| Directory, everyone (current and former) | 211 / 204 | 103 / 89 |
| Directory, California | 71 / 58 | 32 / 25 |
| Directory, Congress by activity | 86 / 79 | 37 / 31 |
| National roll-call strip | 26 / 2 | 21 / 3 |
| Bill list, House bills nationally (count and first page) | 600 / 56 | 107 / 55 |
| Bill list, New York House | 95 / 22 | 19 / 7 |
| Bill list, U.S. Senate | 113 / 22 | 10 / 3 |
| Bill list, New York enacted | 26 / 3 | 16 / 4 |
| Bill list, Congress, "water" | 90 / 33 | 78 / 34 |
| Bill list, California, from a date | 14 / 3 | 8 / 2 |
| Subject menu, New York (live count) | 30 / 17 | 31 / 17 |
| Subject menu, Congress (live count) | 46 / 39 | 57 / 40 |
| Vote grid, California members | 57 / 35 | 32 / 15 |
| Vote grid, Congress members | 84 / 59 | 30 / 22 |
| Search, "water" | 122 / 58 | 64 / 56 |
| Search, "hb 1200" | 4 / 1 | 4 / 1 |
| Search, "member" | 488 / 401 | 480 / 397 |
| Vote record, 18 variants | 7 to 250 / 6 to 10 | 7 to 20 / 6 to 10 |

Every result is the same size before and after. `test/k440-same-results.test.ts` proves the
results and their order unchanged on seeded data (below).

### Key plan lines

- Directory page, everyone. Before: `Nested Loop … Sort Method: external merge Disk: 5400kB`,
  `Buffers: shared hit=147814, temp read=880 written=1293`, 123.7 ms. After: `Nested Loop Left Join`
  over the 50-row materialized page, `Buffers: shared hit=6416`, 52.1 ms.
- Directory count, current. Before: `Aggregate`, seq scans of `people` and `person_roles`,
  `shared hit=3711`, 53.6 ms. After: `Aggregate`, seq scan of `person_roles` only,
  `shared hit=2997`, 13.4 ms.
- Bill count, New York House. Before: `Aggregate`, `shared hit=4071`, 16.9 ms (heap rows through
  `bills_origin_chamber`). After: `Index Only Scan using bills_chamber_session`, `Heap Fetches: 0`,
  `shared hit=377`, 2.75 ms.
- Vote grid count, Congress members. Before: `Seq Scan on votes v (rows=80500)`,
  `shared hit=65679`, 34.9 ms. After: `Index Only Scan using vote_casts_person_lookup` then
  `Index Only Scan using votes_session_of`, `Heap Fetches: 0`, `shared hit=24366`, 11.9 ms.

### Same results

`test/k440-same-results.test.ts` copies the statements as they were on `origin/main` and compares
them with the new code on one seeded legislature: members who switched party (roles that meet),
left and came back, moved from the House to the Senate, sit until a later date, start next month
(a member-elect), share a name, have no activity row or no district, hold a joint-chamber seat,
with parties written as words and as letters; districts 1 to 10, 1A, and AL; and roll calls tied on
a day with and without a time, in committee, removed, a voice vote, in a newer session with only a
committee vote, and in a second legislature. It compares the legislature list; every status and
sort of the directory, page by page (over 300 rows); the party, chamber, committee, and search
filters; the vote grid's total, skipped count, votes, casts, and cursor, page by page for five sets
of members; and the bill list's chamber totals against direct counts.

## Residuals

- **The vote record before the members job has counted a legislature** (`voteRecord` with no
  `ml.member_session_votes` rows) falls back to reading `vote_cast_flags` live. On the sample
  without the job's rows the "broke" filter took about 10 s, which the 2 s ceiling turns into an
  error page. It lasts from a new legislature's first roll calls until the next members job runs;
  making the fallback fast is a separate change.
- **The bill search ranks every match** (`billsByWords`). It is in target on the sample, but its
  cost grows with the number of matches in production.
- **A name search that matches most people** (`searchAll "member"`, 397 ms warm) is an artifact of
  the sample, where every current member's name contains "Member". The same read for a real name
  matches a handful of rows.
- **The live subject count** reads the session's bill rows. It runs only between a session change
  and the next dashboards job.
- **K-437's workspace reads** (out of this task's scope) on the same sample: the people feed's new
  count for a quiet workspace takes 629 ms cold / 107 ms warm, the feed 157 / 127 ms, the layout
  124 / 98 ms. All are under the 2 s ceiling.

## Consequence

- A web read that runs past 2 s fails with SQLSTATE 57014 and the page's error. A new read that
  needs longer sets its own `set local statement_timeout` and says why in a decision.
- A count that should be index-only on `core.bills` relies on the table's autovacuum settings; do
  not reset them without measuring the counts again.
- The directory's page must keep picking rows from narrow keys before it joins the wide columns:
  adding a wide column to the inner select brings back the spilled sort.
