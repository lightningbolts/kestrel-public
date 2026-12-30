# 0278 Cold loads: page-first vote lists, a precomputed national table, and a stored start of service

- Date: 2026-11-27
- Task: K-188

## Context

The owner asked that every action on the site take under 1 second. Read-only `EXPLAIN ANALYZE` on production (a Supabase Micro instance with 256 MB of buffers for a 14 GB database, so cold reads hit disk) found three pages well over that on a cold cache:

- `/votes`: the page query took 1.5 to 3.6 s and its count 1.7 s. The bills join and the two aye and nay subqueries ran for every floor roll call in the legislature before the sort and the limit.
- `/dashboards`: 5.3 s. `legislatures()` ran six queries in turn. The sitting U.S. senators took 1.7 s (no index on `core.person_roles` by chamber and start date), and the summary figures 0.8 s (a filter on `panel` alone, with an index that leads on `scope`, over a 274 MB table).
- `/people?sort=tenure`: 2.15 s. The start of unbroken service (`SINCE_SQL`) was worked out for all of about 8,000 current roles before the sort, and every directory page also counted every sitting member for its filters.

## Decision

- **Floor vote lists pick the page first.** `floorVotePage`, `recentFloorVotes`, and `floorVoteCount` choose and count vote ids from `core.votes` alone, ordered and limited there, then join the bill, the run, and one pass over the casts for the page's rows only (`floorVoteRowsSql`). K-192's `votes_chamber_roll_calls` on `(chamber_id, voted_on desc, voted_at desc nulls last, id desc)` for roll calls serves the order and the count; committee votes are about 1 in 75 roll calls, so the filter on `committee_id` skips few rows, and no second index is kept on the same columns. The order gains `id desc` as a tie-break, so a page never repeats a row.
- **The national dashboard table is one precomputed row.** The SQL function `ml.national_legislatures()` returns every read behind the table as JSON. `kestrel_ml.dashboards` stores it in `ml.dashboard_national` at the end of each hourly run, changed or not, so the sitting senators follow the day. `legislatures()` reads that row and shapes it as before; on a database the job has not run on yet it calls the function live, still one query. An index on `core.person_roles (chamber_id, start_date)` keeps the senators part of the function light.
- **The tenure sort reads a stored start of service.** `kestrel_ml.members` writes `ml.member_activity.service_since` for each member's listed seat, with the same rule as `SINCE_SQL`. The directory uses it when the row's role is the listed seat and works it out live otherwise (a seat the hourly job has not counted yet). The directory's legislature list is its own shared read, so a cold page reads only its own rows.
- **Cold cache entries are a separate task.** An untagged shared read still goes cold after an hour with no traffic. Keeping the main public pages warm is being built on its own branch, with its own decision; this one leaves `sharedRead` and its stale limits as they are.

## Consequences

- The national dashboard table can be up to an hour behind the panels it summarizes, the same as the panels themselves. The senators list changes at most an hour after a change in `core.person_roles`.
- A member's tenure can be up to an hour behind a new role, until the next members run.
- Each of the three pages' reads is now index-bound or precomputed, so even a cold entry reads quickly.
