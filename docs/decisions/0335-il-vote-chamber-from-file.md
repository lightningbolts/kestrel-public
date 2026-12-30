# 0335 An Illinois roll call's chamber comes from its file

- Date: 2026-11-29
- Task: K-257

## Context

K-256 (PR 355) found about 150,000 Illinois casts that cannot link because senators are not seated in the House: Illinois Senate roll calls are stored in `il-lower`.

The cause is in the Open States dump, not in Kestrel's adapters. The Illinois fast adapter (`il_ilga`) writes no votes. Every Illinois roll call comes from Open States, and the reader (`openstates/source.py`) takes the chamber from the vote's organization.

- Open States rewrote the Illinois scraper for the new ilga.gov site on 2024-12-09. From then until 2025-06-04 (upstream commit `ac567ec602`, "IL: votes: fix incorrect actor"), it compared the Votes page's chamber cell, "Senate", with "SENATE". The test always failed, so every roll call was filed under the House.
- Open States last scraped the 103rd General Assembly (2023-2024) between 2024-12-14 and 2025-01-07, inside that window. Open States only scrapes the current session, so those rows were never corrected.
- The 2026-11 dump that the K-03 load read (staging on the archbox, read only) holds 11,923 roll calls for the 103rd. All of them carry the House organization: 5,860 are House files and 6,063 are Senate files (2,026 floor, 4,037 committee), with 164,448 casts.
- Open States matches cast names among the vote organization's members. On those Senate votes, 3,722 casts carry an OCD person id, and each one names a House member, for example the Senate's "Johnson" linked to Rep. Gregg Johnson. In core those casts are credited to the wrong person.
- The 102nd and 104th General Assemblies are filed correctly. The 104th was rescraped after the upstream fix. The older sessions predate the rewrite.
- The same window also filed nearly every 103rd action under the House (upstream `fad228cb12`, fixed 2025-01-15): 158,646 of 158,649 actions in the dump. That is a separate problem (see Consequence).

The scraper keeps the roll call's PDF URL as the vote's `dedupe_key`, for example `https://beta.ilga.gov/Documents/legislation/votehistory/103/senate/10300HB3402_05042023_061000T.pdf`. The path names the chamber on all three generations of the site (`/legislation/votehistory/102/senate/...`, the beta site, and today's `/Documents/legislation/votehistory/104/house/...`). The file is the chamber's own record.

## Decision

- **The file's chamber wins.** The reader reads `dedupe_key` with each vote. For a jurisdiction listed in `_VOTE_FILE_CHAMBERS` (only Illinois: `/votehistory/<GA>/house/` is `il-lower` and `/senate/` is `il-upper`), the chamber the URL names replaces the organization's. A URL that names no chamber leaves the organization's chamber in place.
- **A moved vote drops its OCD ids.** When the file's chamber differs from the organization's, Open States matched the names in the wrong chamber, so the reader drops each cast's OCD person id. The committer then matches the names among the file's chamber's members, as it does for any cast with no id (decision 0267).
- **Vote identity does not change.** `core.votes.source_key` (the Open States vote id) is the only unique key, and the move keeps it, so `write_vote` updates the row in place: same id, same source key, and new casts. `vote_identity` (decision 0043) does include the chamber. It is used only when a source gives a stored roll call a new key, and a rerun of the same dump gives the same keys, so no second copy is written. The 103rd has no live copies to match, because the live runner reads only the current session.
- **The catch-up re-reads the dump as a backfill.** The new `--misfiled-votes` flag of `python -m kestrel_ingest.openstates.backfill` picks the states with a stored Open States vote whose chamber is not the one its file names. It compares the dump's file URLs with `core.votes.chamber_id` by source key, through the unique index. The rerun is a backfill run: each bill whose snapshot changed is rewritten with no events and no deliveries (rule 5). The bill's `content_hash` and `changed_at` move, because the stored content changed (rule 4). Bills the live runner wrote are kept as they are (decision 0043). A moved state is not picked again, and a third read writes nothing. `infra/worker/jobs/k03-backfill.sh --relink` passes the flag too, so a later relink includes it.
- Nothing is edited by hand. There is no migration, because no column or key changes.

## Consequence

- After the catch-up, the 103rd's 6,063 Senate roll calls are in `il-upper`, their casts link to senators, and the 3,722 casts credited to House members are no longer counted on those members' records.
- The catch-up needs the restored 2026-11 dump (the archbox staging database holds it) and the migrations that main needs, because the worker's schema guard skips a job while the database is behind the code (decision 0328).
- Committee roll calls from the same scrape have no motion classification, so they are stored as `motion_kind = 'other'`, not `'committee'`. The file URL (`/committeevotes/`) would say so. That is left for its own task, because it changes how those votes are stored and shown.
- The 103rd's actions filed under the House are not fixed here. The chamber is part of `action_hash` (rule 8), so moving them changes action identity and needs its own design.
