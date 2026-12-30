# 0326 Colorado voice votes with excused members, and vote pages that cannot be read

- Date: 2026-11-28
- Task: K-254
- Builds on: decision 0257 (the Colorado fast adapter), 0149 (stop on a changed shape)

## Context

The `co-leg` live run of 2026-11-28 23:22 UTC failed all 115 bills it tried with "a vote page
mixes voice and recorded votes". Each failing page was a committee motion that passed "without
objection": every member tagged `voice-vote`, except one member tagged `Excused` (HB26-1325 has
eight such pages). The page prints no counts. The parser read the Excused tag as a recorded
vote, called the page mixed, and raised `ShapeChanged`. The adapter parsed every vote page of a
bill inside the bill's parse, so one such page dropped the bill's whole update: history,
versions, sponsors and every other vote.

## Decision

1. **An absent or excused member on a voice vote is attendance, not a vote.** A page with
   voice-vote tags whose only other tags are `Absent` or `Excused` is a voice vote
   (`record_kind = 'voice'`), stored as the other Colorado voice votes are: no casts and no
   counts. A page with a Yes, No or Senate Rule 17 tag beside voice-vote tags is a real mix the
   parser cannot split, so it still raises `ShapeChanged`.
2. **A vote page that cannot be read fails only that vote.** The adapter leaves the vote out of
   the snapshot, names it in `BillSnapshot.votes_unread` (kept out of the content hash), and
   commits the rest of the bill. The commit does not remove a stored vote whose key is in
   `votes_unread`, and does not re-key it to another vote. The live run logs each such page as
   an error (`<bill> vote`) and counts it (`votes_unread`), so the run is `partial` and the
   shape change is seen. The bill page itself failing still fails the bill.

## Consequence

The 115 bills commit on the next run. A future vote page shape change costs that one vote, not
the bill, and a vote stored earlier stays until its page reads again. The `votes_unread` field
is open to any adapter that parses votes from their own pages.
