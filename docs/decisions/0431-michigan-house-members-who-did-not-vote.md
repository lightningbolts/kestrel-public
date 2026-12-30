# 0431 Michigan House members who did not vote

- Date: 2026-12-01
- Task: K-360. Builds on decisions 0045 (patches to the pinned scrapers), 0161 (Michigan's votes
  stay with Open States), 0376 (the Michigan Senate patch and its baseline), 0025 (held alerts),
  0043 (the silent baseline).

## Context

The completeness audit of 2026-12-01 found 736 of 749 live Michigan House floor roll calls of
2025-2026 with `counts_match = false` (the Senate: 3). A typical one stores the counts `{yes 76,
no 27, excused 0, "not voting" 7}` and the casts `{aye 76, nay 27}`.

### Where the casts are lost

The task named the Michigan fast adapter's vote parsing. That adapter parses no votes (decision
0161, decision 6): every Michigan roll call comes from Open States, and `openstates.source`
copies `os.opencivicdata_personvote` into casts as it is, mapping "not voting" to `not_voting`
and "excused" to `excused`. The casts are lost in the Open States Michigan scraper
(`scrapers/mi/bills.py`, pinned `7760a72`):

- A House journal prints a roll call's **Yeas and Nays by name and nothing else**: no "Excused"
  or "Not Voting" list. Checked on the two House journals recorded for this task: House Journal
  69 of 2026-09-22 (roll call 372, HB 4135: "Yeas—101 ... Nays—2 Carra Paiz In The Chair: Smit")
  and House Journal 54 of 2025-06-05 (roll call 143). So there is no "not voting" list to parse.
- The bill's history line prints the totals ("Roll Call #372 Yeas 101 Nays 2 Excused 0 Not
  Voting 7"). The scraper takes the excused and not-voting counts from it ("House journals don't
  name excused or non-voting members") and stores no casts for them. Every House roll call with
  any member not voting therefore fails the vote sums check.
- The same journal opens with the day's roll, **every member by name**, with "—present",
  "—excused" or "—absent" (110 members on both journals). On roll call 372 the members on that
  roll who are on neither list are exactly seven: Scott, Thompson, Carter B., Cavitt, Whitsett,
  Wilson, Wooden. Five were excused at the opening roll and two were present; the House counts all
  seven as "Not Voting" and none as "Excused". On roll call 143 they are four: Andrews, St.
  Germaine, Hoadley, Whitsett.

No decision says the gap is intended. Decision 0376 left the House's excused and not-voting
counts as counts only, without discussing them.

## Decision

1. **A second Michigan patch, not a journal reader.**
   `infra/openstates/patches/mi-unnamed-house-voters.patch` changes only `scrapers/mi/bills.py`,
   and applies after `mi-senate-vote-names.patch` (the image applies patches in name order; its
   context is that patch's output). The Michigan fast adapter is unchanged.
2. **The members who did not vote are the journal's own roll minus the named lists.** When the
   scraper finds no excused or not-voting names (the House's form) and the history line prints a
   non-zero excused or not-voting total, the members on the journal's opening roll who are on
   neither the Yeas nor the Nays become casts with the House's option:
   - only when every yea and nay is a member on that roll, once, and the members left are exactly
     as many as the printed excused plus not-voting totals;
   - all "not voting" when the printed excused total is 0, all "excused" when the not-voting
     total is 0;
   - when both totals are above zero, a member the opening roll marks excused or absent is
     excused and the rest did not vote, and only if that gives the printed excused total.
   Anything else adds no casts, as before: the counts stay the printed totals, the vote fails
   the vote sums check, and its alert is held (decision 0025). As in decision 0376, the roster is
   the chamber's record of that day, never Kestrel's legislators or any roster outside the
   journal. Names are compared with runs of spaces collapsed ("Carter,   B." on the roll).
3. **Fixtures.** House Journals 54 (2025-06-05) and 69 (2026-09-22) and HB 4135's bill page,
   recorded once on 2026-12-01 at one request per second with the rule 13 User-Agent, are in
   `services/ingest/tests/fixtures/mi_votes/` and its mirror `infra/openstates/tests/mi_votes/`.
   `expected.json` gains `house_bills` (roll calls 143 and 372), which the image's
   `check_mi_votes.py` now checks too: without this patch it fails on both. The harness's
   stand-in 404 also gains the `text` that scrapelib's `HTTPError` reads, so a bill page that
   links a journal the fixtures do not hold (HB 4135's Senate roll call) is skipped, as the
   docstring says.
4. **Tests.** `test_k360_mi_house_not_voting.py` checks `house_bills` against the journals with
   no Open States code (every member once; yeas, nays and not voting equal the printed totals),
   runs each roll call through `openstates.source._vote` and `counts_match` (true; false without
   the not-voting casts, as production holds today), and commits the correction over the stored
   copy as a backfill and as a live run: no event either way, and a second run changes nothing.

## How production's 736 roll calls get corrected

No production write is part of this change, and no Kestrel command reads anything new: the
Michigan House's journals are not raw objects Kestrel stores (rule 3 holds for the scraper's
output, which the Open States runner stores as `openstates-scrape://mi/bills`), so the
correction comes from the next scrape with the patched image.

- Michigan's bills scraper re-reads every bill of the current session, and each bill's every
  roll call, on every run (decision 0376). openstates-core updates a re-scraped vote in place
  under its id, and the committer replaces the vote's casts and sets `counts_match` again. A vote
  already stored under that key writes no `vote.recorded`, so a live run is silent; if Michigan's
  first run after the K-03 gate is still to come, it is the baseline backfill (decision 0043),
  silent too. No vote's counts change (they were already the printed totals), so no roll call is
  re-keyed.
- **Steps for the owner:** merge, rebuild and deploy the scraper image (`infra/openstates/`; the
  build runs `check_mi_votes.py`), then let the next scheduled Michigan run happen. There is no
  separate reload command and so no dry run; the check below is the proof.
- **Check after that run:** `select count(*) filter (where counts_match is false), count(*) from
  core.votes where chamber_id = 'mi-lower' and voted_on >= '2025-01-01' and removed_at is null
  and record_kind = 'roll_call'` should fall from 736 of 749 to a handful: the roll calls where
  the journal's roll and the totals do not fit (decision 2).
- **Held alerts go out when the correction lands.** A House roll call a live run announced
  (`vote.recorded`) while it failed the check has its email and Slack deliveries held as
  'pending' (decision 0025, `alerts.holds`). The vote writer sets `counts_match` from the new
  copy, and a later fetch that adds up is one of the ways decision 0025 lifts a hold, so the
  first run after the deploy releases them, each with the corrected counts (`current_payload`).
  That is decision 0025 as written, and this change keeps it; but the alerts can be weeks old.
  Before the deploy, the owner can count them read-only: `select count(*) from core.event_keys k
  join core.votes v on v.source_key = k.dedupe_key where k.type = 'vote.recorded' and
  v.chamber_id = 'mi-lower' and v.counts_match is false and v.checked_at is null`. If the
  number is large and old alerts are not wanted, that is a question for the owner (for example,
  closing those pending deliveries before the deploy); this change does not decide it.
- Session 2023-2024 is not re-scraped by scheduled runs (decision 0376, same open question).

## Consequences

- A Michigan House roll call now names every member: aye, nay, and the members the House counts
  as excused or not voting. Where the journal's roll does not fit the totals, nothing is guessed
  and the vote is held as before.
- When `OPENSTATES_SCRAPERS_SHA` moves, both Michigan patches must still apply with no fuzz, or
  the build fails. If upstream takes the change, the patch is deleted.
