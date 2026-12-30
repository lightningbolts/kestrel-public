# 0333 A cast the source printed twice is stored once

- Date: 2026-11-29
- Task: K-256. Builds on decisions 0025 (held vote alerts), 0106 (casts replaced with the vote) and 0267 (cast names).

## Context

Some roll calls in the Open States dump list one member's cast twice: the same name, position and ids. The Alabama Senate's vote on HB115 reports 35 members and lists 70 casts, every one twice. The New York Assembly has partial repeats (177 casts against 153 reported). The name matcher refuses a person whom two casts match (decision 0267), so every repeated member stayed unlinked, and the vote failed its count check. In the 1% sample about 160 unlinked casts were repeats like these (NY, TX, OR, and on retired copies ID and WY).

The same printed form can also be two real members: Georgia prints "CAMPBELL" for two members named Campbell, and their counts add up.

## Decision

- **The rule** (`commit.unrepeated`). Two identical casts (printed name, position, person, Open States id and source member id all the same) are one cast printed twice only when that position has more casts than the source reported, and still has at least the reported number with the copies gone. Then the copies in that position are dropped and the first kept. A position with no reported count, a vote with a count label we do not know, and a position whose casts add up are left as printed, so Georgia's two Campbells stay.
- **Where.** `write_vote` stores the casts by this rule, and `counts_match` checks the counts by it. The snapshot and its content hash keep the source's list, so `changed_at` moves only when the source changes (rule 4). `relink_casts` counts a repeated cast once and links a stored row only when it is the only stored row of its name and position.
- **Stored votes.** `commit.drop_stored_repeats` deletes the unlinked stored copies by the same rule. It runs in `relink_chambers` before the name matcher, so the catch-up (`python -m kestrel_ingest.pipeline.legislators`) and each people import clean the votes they relink. A vote whose casts then add up takes `counts_match = true`, unless it announced a `vote.recorded` event: its held alert (decision 0025) stays held until a person checks it or a fetch stores counts that add up, so the catch-up never sends an old alert. It writes no events (rule 5).

## Consequence

- The casts on a vote stored by this rule can be fewer than the source printed. A repeat the source corrects later is replaced with the vote's casts as usual.
- A repeat in a position the source did not count stays, and stays unlinked.
