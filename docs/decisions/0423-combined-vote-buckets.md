# 0423 A combined vote bucket matches the casts it covers

- Date: 2026-12-01
- Task: K-352. Builds on decisions 0025 (held vote alerts) and 0333 (repeated casts).

## Context

`counts_match` mapped each reported label to one cast position (`other` and `not voting` both to `not_voting`) and needed every position to match exactly. Many sources print one bucket for everyone who did not vote aye or nay, while the casts name the reason. The completeness audit of 2026-12-01 found votes that add up stored with `counts_match = false`, which holds their `vote.recorded` alerts and counts them as failures of the vote sums check (AGENTS.md section 6):

- SC House, every current-session roll call: reported `{yes 95, no 15, other 14}`, casts `{aye 95, nay 15, excused 10, not_voting 4}`.
- CO House and Senate: `{yes 36, no 26, other 3}` against `{aye 36, nay 26, excused 3}`.
- FL Senate: `{yes 36, no 1, "not voting" 2}` against `{aye 36, nay 1, excused 1, not_voting 1}`.

Real mismatches exist too and must stay flagged: HI House `{yes 48, no 1, "not voting" 2}` against `{aye 1, nay 1, not_voting 2}`, and MI House `"not voting" 7` with no non-voting casts.

## Decision

- **The rule** (`pipeline.commit.counts_match`). Aye and nay must match exactly, as before (paired casts are not counted as aye or nay). Every label printed on its own (`present` or `abstain`, `excused`, `absent`, and `not voting` when it is not a bucket) also matches exactly. A combined bucket is `other`, and `not voting` when the source prints no present, excused or absent label. The buckets' total must equal the casts in every position other than aye and nay that no label of its own covers: not voting, excused, absent, present, paired aye and paired nay (paired members are not counted in the official aye and nay tally, decision 0080). A label we do not know still fails the check.
- **Stricter in one case.** Before, `not voting` alone compared only with `not_voting` casts and ignored excused or absent casts the source had not counted. Now those casts are part of the bucket, so a vote whose `not voting` count leaves out an excused member fails. A source that prints a label for every reason is unaffected.
- **Stored votes.** `python -m kestrel_ingest.maintenance recount-votes [--dry-run] [--jurisdiction <abbr>]`, run as `kestrel_normalizer` (`KESTREL_NORMALIZER_DATABASE_URL`, rule 2), recounts stored votes whose `counts_match` is false from their stored `reported_counts` and casts, 500 votes a commit, and writes through `commit.recount_votes` so `pipeline/commit.py` stays the one writer of `core.votes` (`test_single_writer.py`). As `drop_stored_repeats` (decision 0333), it sets `true` only on a vote that never announced a `vote.recorded` event. A vote that did holds an alert (decision 0025): the command lists it, unchanged, for a person to release with `python -m kestrel_ingest.alerts.holds check <vote id> --by <name>`, so a catch-up never sends an old alert (rule 5). An announced vote a person already checked is counted, not listed. It writes no events and no deliveries; a second run changes nothing. `--dry-run` prints the counts per chamber and rolls back.

## Consequence

- Votes from sources that print a combined bucket now pass the vote sums check when their casts add up, and their new alerts are no longer held.
- Announced votes that add up keep their held alert until a person checks them; the command's list is the queue.
- A vote whose `not voting` count leaves out excused casts the source named now fails where it passed before; the vote writer sets it false on its next fetch.
