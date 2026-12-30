# 0902 The votes that decide a bill, and how every list of options behaves

- Date: 2026-12-23
- Task: K-1031

## Context

On H.R. 1 the Connections page named two House members who broke with their party and no senator. It
read one vote, the bill's newest floor roll call (House concurrence, July 3, 2025), and spoke as if
that were the whole bill. Senate passage (Collins, Paul, Tillis) and the first House passage (Massie,
Davidson) were stored and never read. The owner also found the record pickers without the sliding
highlight, the searching state and the motion the rest of the site has, and asked why new parts keep
missing them.

## Decision

1. **Deciding votes.** A bill's deciding votes are its floor roll calls of kind passage, concurrence
   and override (`lib/decidingVotes.ts`). Connections reads the newest six, in both chambers. A chamber
   with none gives its newest floor roll call. Amendment and procedural votes stay off the map; the
   page says how many there are and links to the bill's votes.
2. **One record per member.** The line names the member's newest break and its chamber ("Nay on Senate
   passage"). A member who broke on more than one vote has each listed with its roll call.
3. **Twelve names on the map.** Chambers and parties take turns for the twelve. The rest are counted,
   and the Table view lists them all.
4. **Notes speak for one chamber.** "Nobody broke with their party in the House on ..." never stands
   for the whole bill. Split parties, casts with no party and unmatched names are told per vote. A party
   whose Ayes and Nays are equal is named ("The Democrats split evenly on House passage, ..., so no one
   broke with the party."), whether or not another party has breakers.
5. **One vote drawn for a bill** (the bill page, the workspace bill page, the path finder, My record)
   is the newest deciding vote, or the newest floor vote when there is none. My record's caption says so.
6. **Ties.** A stored result is printed as stored. A page never works out "failed" from equal counts,
   because a presiding officer's tie-break is not a member's vote.
7. **Lists of options.** Every menu, listbox, suggestion list, chip row and segmented control slides
   one highlight (`lib/glide.ts`, `GlideGroup`, `SegThumb`), and opens and closes with the menus'
   motion. A field that fetches as the reader types uses `components/Searching.tsx`.
   Rows kept from older words are dimmed and cannot be chosen by mouse or keys until the answer to the
   typed words arrives. An arrow key that opens a closed list keeps the row it marks. A list that opens
   upward takes all its room once words are typed, so a later answer moves no row.
8. **The check.** `test/k1031-options-check.test.ts` fails on a list without the highlight, a stock
   control, a browser clear button, or a fetching field without the searching state. An exception is
   one entry with a written reason. It starts with one: global search, where the searching state was
   first drawn, until it takes the shared parts.

## Consequence

- One query reads all the votes, casts by `vote_id` only, and each member's name once.
- The cache key for a bill's connections is new, so an answer in the old shape is never read.
- The rule is in `AGENTS.md` section 8, so a later builder reads it before drawing a list.
