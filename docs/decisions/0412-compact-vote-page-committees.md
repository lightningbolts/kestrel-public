# 0412 Vote pages send a compact committee list, roll-call names never prefetch, and other votes name their committee

## Context

The website speed and data reviews (2026-12-01, K-340) found four things on the vote pages:

- The committee seats behind the in-place committee highlight (K-326, decision 0399) went to the
  browser as one `{committeeId, personId, chair}` row per seat. A 100-seat Senate roll call carried
  1,306 rows, 168 KB of a 355 KB page; decision 0399 had estimated 100 KB for a whole 435-seat
  House.
- The roll call's member names (every seat, up to 435) and the "Changed sides" table linked to
  `/people/<id>` with Next's default prefetch, against decision 0398 (dense tables set
  `prefetch={false}`).
- "Other votes on this bill" read no committee, so a committee vote showed only its chamber.
- The voting record's source line called `sourcesFor` with no legislature, so it could cite an
  adapter's newest run of another state.

## Decision

1. **Committee seats as seat indexes.** The page's committee seats are, per committee, the indexes
   of its members in the seat list the page already sends, and the indexes of its chairs:
   `CommitteeSeats = { id, seats: number[], chairs: number[] }` in `lib/seats.ts`. The server reads
   the same rows as before (`committeeSeats` in `lib/data/votePage.ts`) and `committeeIndex` turns
   them into indexes; a person with no seat on the vote is left out. `withCommittee` highlights and
   rings from the indexes, and still accepts rows (it indexes them first), so a caller holding rows
   draws the same seats. About 1,300 seats on 50 committees come to under 15 KB.
   `committeeIndex` lives in `lib/seats.ts`, a pure module, because the client component
   `VoteViews` must not import the server data module.
2. **Cache key.** The shared-cache key of the public vote page is now `vote-page-3`, so no entry of
   the old shape is read.
3. **No prefetch on roll-call names.** `Member` (the full roll call and the seat lists) and the
   changed-sides table pass `prefetch={false}` to `PersonName`, as decision 0398 asks of dense tables.
4. **Committee in other votes.** `otherVotes` left-joins `core.committees` and returns
   `committeeName`; the "Where" column shows the committee's name, else the chamber's, as the vote
   head's own `where()` does.
5. **Voting record sources by legislature.** Each record row carries its bill's jurisdiction, else
   its chamber's, and `voteRecord` passes them to `sourcesFor`, so a run of another state is never
   cited.

## Consequence

- A vote page's committee part grows with the committee seats as a few digits each, not as two
  UUIDs; the seat list it indexes was already on the page.
- Hovering a name in a roll call no longer warms the person page; a click loads it as any link.
- The "Where" column of "Other votes" can say a committee's name where it said the chamber's.
