# 0523 Read a chamber's zone once, and stop a member's record walk at the page

- Date: 2026-12-04
- Task: K-470

## Context

A crawl of production links on 2026-12-04 found U.S. House committee pages and a New York member's page failing with 500s. They took 4 to 6 seconds even when they loaded. The web's statement limit is 2 seconds (`apps/web/lib/db/index.ts`). Read-only EXPLAIN ANALYZE in production showed two causes.

1. `chamberMakeup` (the public committee page, and the public and workspace chamber pages) filters sitting members with `sitting("r")`. With no zone passed, that filter looks up the chamber's time zone through a subquery on each role row's own chamber. The U.S. House has 25,609 historical roles, so the head query alone took 1,653 ms. With the zone read once it takes 33 ms. The seats query had the same filter.
2. The vote record (`lib/data/voteRecord.ts`) chose its page from a `keys` list that joined every one of the member's casts in the session. For a New York member with 15,525 casts in all, that was 2.6 s cold, past the limit.

## Decision

1. Both `chamberMakeup` queries pass `chamberZone("$1")`, the zone of the chamber the query is for, to `sitting`. The other callers of `sitting` already pass a zone column of the row's own jurisdiction or a parameter. `listedRole` reads one person's roles, which is a few rows.
2. The record's `keys` walk the session's roll calls newest first (`votes_session_roll_calls`) and check each for the member's cast (`vote_casts_person`). With no search and no filter, every key becomes a row, so the walk stops at the page's size plus one: 187 ms for that member. With a search or a filter it still reads the whole session, because rows may drop out. That took 1.4 s cold for the same member in his largest session.

## Consequence

`apps/web/test/k470-slow-chamber-record.test.ts` fails if a chamber query looks up the zone per row, or if the record's unfiltered walk loses its limit. A filtered record for a member with very many casts is still the slowest read on the page. If it nears the limit, the next step is to store each member's roll-call list per session in `ml`.
