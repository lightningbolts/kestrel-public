# 0296 The congress-legislators import fills party on Congress casts

- Date: 2026-11-28
- Task: K-208 (House roll calls counted as all independents)

## Context

The House Clerk writer links each cast to its member by Bioguide id, from `core.people`, and then fills `party_at_vote` and `district_at_vote` from the member's role in the chamber (`commit.fill_cast_roles`, decision 0053). A member can be in `core.people` before their House role is stored. That happens, for example, while the first `congress-legislators` load is running. A roll call written in that gap keeps linked casts with no party. A roll call whose payload has not changed is never written again, so nothing fills those casts later. The Open States people import refills its people's casts (decisions 0110 and 0273). The congress-legislators import did not.

On production, 28 House and 5 Senate roll calls (12,569 casts) were linked with no party. These were mostly roll calls written on 2026-11-22 while the first load ran. The vote page's party table showed each of those House votes as "Independents 401 Aye".

## Decision

`congress.legislators.import_legislators` uses the same two steps as the Open States people import:

- When a person's roles change, it refreshes that person's casts in the same item (`cast_parties.votes_of` and `cast_parties.fill` with the person as changed).
- After all files are read, it fills any linked cast with no party among the loaded people's casts in `us-lower` and `us-upper`. It runs in bounded batches, each committed when the run commits as it goes (decision 0273).

The fill writes only casts. It writes no events, no deliveries, and no change to any vote or bill, and it never writes a null over a stored value.

## Consequence

- The first daily `legislators` run after the deploy fills the 12,569 casts. Later runs find nothing to fill unless a roll call was written in a new gap.
- Each run makes about one lookup per 25 loaded people (about 500 for 12,600 people), and each lookup reads the partial index `vote_casts_no_party`.
- The vote writer's own fill is unchanged.
