# 0515 Party unity on workspace pages comes from a precomputed table

- Date: 2026-12-04
- Task: K-462. Carries out what decision 0012 set aside for this case; extends decision 0279.

## Context

On 2026-12-04 every workspace vote page for a large chamber returned a 500 ("This page did not
load"), for example a U.S. House roll call of the 119th Congress at
`/w/<workspace>/votes/<id>`. The public page for the same vote loaded. The workspace read
(`voteSeats` in `apps/web/lib/data/votePage.ts`, with `unity: true`) left-joined
`core.party_unity`, a plain view that groups `core.vote_cast_flags` over every cast of the
session, and so works out a party majority for each of them. In production, `EXPLAIN ANALYZE` of
only the casts of that one vote joined to the view hit the statement timeout. The workspace
chamber page (`chamberMakeup` with `unity: true`) joined the same view. AGENTS.md rule 25 forbids
a heavy query when a page opens.

Decision 0012 made the view, and said that if a full session made the vote page slow,
`party_unity` should become a precomputed table, with the same columns. Decision 0279 (K-192)
already has `kestrel_ml.members` count each person's roll calls and party breaks per session into
`ml.member_session_votes`, by the rules of `core.vote_cast_flags`, in batches of whole roll calls,
recounting a legislature when a run may have changed it (decisions 0146, 0373, 0378).

## Decision

- **A table.** `ml.member_party_unity` holds one row per member, session, and chamber, with the
  view's columns: `with_party`, `eligible`, `broke_with_party`, and `unity`, a stored generated
  column `round(with_party / eligible, 4)` as the view rounds it. A member with no eligible roll
  call has no row, as in the view. It also stores `jurisdiction_id`, the unit the job recounts.
- **Written by the voting-record job.** The same `COUNT_SQL` statement in
  `kestrel_ml.members.votes` that writes `ml.member_session_votes` and `ml.member_party_breaks`
  writes it, from the same party majorities, so a person's party breaks on the person page and on
  the vote page agree. Each batch of roll calls adds its counts into the row, and a legislature's
  rows are deleted and written again in one transaction. Only ML jobs write `ml` (rule 2).
- **Read by the workspace pages.** `voteSeats` and `chamberMakeup` join
  `ml.member_party_unity` on person, session, and chamber, a primary-key lookup per seat. No page
  reads `core.party_unity`. A session the job has not counted yet shows no unity, never a live count.
- **The view stays.** It is the formula's reference: the job's test checks the table against it
  row for row on the fixtures, also in batches of one roll call.
- **Public pages are unchanged.** They still read no unity (decision 0048).

Why not the normalizer, or a trigger: casts are written by dozens of adapters and fill steps,
and linked, relinked, and given a party later. A member's unity depends on every other cast of the
member's party on each roll call, so each write would have to recount the whole roll call's
members, and a backfill writes millions of casts. The voting-record job already recounts each
changed legislature within the hour (and every legislature at least once a day), and it is the
pattern decision 0279 chose for the same figures.

## Consequence

- Workspace vote and chamber pages for any chamber read a few hundred indexed rows instead of a
  session's casts.
- Unity on a workspace page can lag a new roll call by up to an hour, until the next
  `kestrel_ml.members` run (cron at 47 past each hour). The vote's own party breaks are still read
  live for that one vote.
- After deploy the table is empty until each legislature is counted again. Counts older than a
  day recount on their own; to fill every legislature at once, run
  `python -m kestrel_ml.members --all-votes` on the worker once.
- The job reads a cast's stored `party_at_vote`, as `ml.member_session_votes` does; the view falls
  back to the person's role on the vote date when that copy is empty. The `vote_casts_role` trigger
  fills the copy from the nearest role on insert (decision 0306), so the two differ only for a cast
  whose member had no role at all when it was written.
