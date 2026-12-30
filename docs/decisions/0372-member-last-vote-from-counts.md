# 0372: The directory's newest vote comes from the voting-record counts

## Context

The hourly members job (`python -m kestrel_ml.members`) rebuilds `ml.member_activity`, then recounts the voting records (`ml.member_session_votes`, decision 0279). The rebuild found each person's newest roll call by grouping all of `core.vote_casts`: 21.5 million rows, 9.4 GB with its indexes. On production it averaged 77 seconds and read 411,000 blocks (3.2 GB) per run, and from 2026-11-29 09:47 UTC every run passed the 2-minute statement timeout. Because the rebuild ran first and raised, the voting-record counts never ran either, so both tables went stale together. The counts also stopped at the first legislature whose count raised, leaving every legislature after it uncounted.

## Decision

- `last_voted_on` in `ml.member_activity` is the newest `last_voted_on` of the person's rows in `ml.member_session_votes`. Those rows count the same roll calls (standing, `record_kind = 'roll_call'`, cast linked to a person) and are recounted per legislature only when its casts may have changed (decision 0146).
- The job recounts the voting records first, then rebuilds the directory.
- A legislature whose vote count raises is rolled back, reported, and counted again on the next run. The legislatures after it still count, the directory still rebuilds, and the job exits 1 so the failure shows.

## Consequence

The directory rebuild no longer reads `core.vote_casts`. A person's newest vote can lag by as long as their legislature's vote count does, at most one run when that count succeeds. A legislature whose count keeps failing keeps its last counts, and its people their last newest vote, until the count succeeds.
