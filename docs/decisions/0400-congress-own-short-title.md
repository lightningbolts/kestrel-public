# 0400: A Congress bill's own short title, and a quiet re-normalize from raw payloads

- Task: K-327
- Date: 2026-11-30
- Builds on: decisions 0005 (K-04 BILLSTATUS backfill), 0008 (one normalizer), 0015 (Congress live runners), 0033 (the first BILLSTATUS run), 0108 (quiet restage)

## Context

Production (read-only, 2026-11-30) showed the 119th H.R. 1 as "FEHB Protection Act of 2025" and
the 118th H.R. 1 as "Transparency, Accountability, Permitting, and Production of American
Resources Act". Both are short titles for one part of the bill. `_short_title()` in
`congress/billstatus.py` took any title type that started with "short title" and ranked it by
the first of "as enacted", "as passed", "as reported", "as introduced" it contained. BILLSTATUS
also lists short titles for portions of a bill ("Short Titles as Enacted for portions of this
bill"), which contain "as enacted" and so ranked first.

We counted every title type in two govinfo bulk files (118th H.R. and 117th S., 15,921 bills,
fetched once on 2026-11-30 for the survey and not kept). Besides the four "as ..." families
there are:

- 14 portion types: "... for portions of this bill", "Short Titles for portions of this bill
  from ENR (Enrolled) bill text", "Other Short Titles for portions of a bill", and so on.
- Types named for a printed text: "from ENR (Enrolled) bill text", "from RFS (Referred to
  Senate) bill text" (the text the House passed), "from PCS (Placed on Senate Calendar) bill
  text", "from Engrossed Amendment Senate bill text" and its House twin.
- "Other Short Titles", and "Popular Titles" (an informal name, not a short title).

The 119th H.R. 1 has no whole-bill short title as enacted (the Senate struck the House's short
title section); "One Big Beautiful Bill Act" is its short title as passed House, as reported,
and from the PCS text. Twelve of the 15,921 bills have only portion short titles; each one's
display title is its official title.

## Decision

1. **Portion types are never the bill's short title.** A title type is a candidate only when it
   contains "short title" and does not contain "portion".
2. **Rank of the bill's own short titles** (`billstatus.short_title_rank`), best first:
   as enacted; from the enrolled (ENR) text; as passed by the later chamber (the chamber that
   is not the bill's origin; "from Engrossed Amendment" and "from RFS/RFH" count as passage
   by the chamber they name); as passed by the origin chamber; as reported or from the PCS
   text; as introduced; any other short title. Within one rank an "as ..." type wins over a
   type named for a printed text ("as Passed House" over "from RFS ... bill text", which lists
   the same titles), then the first listed wins. A type often lists the acronym and the
   spelled-out name in no fixed order; this keeps today's choice where it was already right.
3. **No candidate, no short title.** A bill with only portion short titles stores no short
   title, and the site shows its title. The display title is not used: in every case found it
   is the official title, which `core.bills.title` already holds.

The survey's 15,921 bills give a different short title for 64 bills under the new rule. Twelve
lose a portion's title for none. The rest move to the bill's own name, for example the 118th
H.R. 2670 from "CONVENE Act of 2023" to "National Defense Authorization Act for Fiscal Year
2024", the 118th H.R. 4366 to "Consolidated Appropriations Act, 2024", and the 117th S. 1605
from "Blocking Deadly Fentanyl Imports Act" to the NDAA for Fiscal Year 2022. A handful move
between a bill's acronym and its full name because the enrolled text or the later chamber
lists the other first (the 118th H.R. 1432 "VSO Equal Tax Treatment Act" to "VETT Act"); both
are the bill's own titles.

### Does a title change record an event today?

No. `pipeline/commit.py` records events for a new bill, actions, stage moves, versions, votes,
hearings, fiscal notes and law dates, and none for `title` or `short_title`. A short title
change still changes the snapshot's `content_hash`, so the bill is rewritten and `changed_at`
moves (rule 4). On a live run, a bill whose next BILLSTATUS file changes only its title would
therefore be rewritten with no event; a bill whose file also has a new action records that
action's event, as it would have anyway.

### The correction: a quiet re-normalize from stored payloads

Bills that govinfo does not send again would keep the wrong short title, so the fix ships with
a command that re-normalizes the stored Congress bills from their raw payloads:

    python -m kestrel_ingest.congress.renormalize --dry-run [<congress> ...]
    python -m kestrel_ingest.congress.renormalize [<congress> ...]

- It reads, for each bill the `govinfo` source holds, the raw object that last changed it
  (`core.bills.raw_object_id`: the K-04 bulk zip or a live run's single file) from the raw
  store (R2 on the worker, `R2_*`; else `KESTREL_RAW_DIR`), checks its SHA-256, and parses it
  again. It never fetches a source (rule 3). A missing or mismatched object is counted and
  listed in the run's errors, not fetched again; so is a bill whose write fails, and the
  run ends `partial`.
- `--dry-run` prints each short title that would change and the count, and writes nothing, not
  even a run row.
- The real run writes only the bills whose short title changes, each through
  `pipeline.commit.write_snapshot` as a **backfill** (rule 5): no events, so the dispatcher has
  nothing to deliver. It logs one backfill run, adapter `congress-renormalize`, jurisdiction
  United States. A separate adapter name keeps the run out of the BILLSTATUS checks for a
  finished backfill (decision 0033) and out of the health check, which reads live runs.
- Each write locks the bill and checks that its `raw_object_id` is still the one read; a bill a
  live run rewrote in between is left alone (counted as `moved_on`).
- A rewritten bill is the whole new snapshot, so anything else the current parser reads
  differently from that payload (a sponsor matched since, `session_ended`) is written with it,
  still with no events. `changed_at` moves for each rewritten bill, as rule 4 asks.
- A second run finds nothing to change and writes nothing.

The production run is the owner's call: first the dry run on the worker, then the real run, from
the worker with `KESTREL_NORMALIZER_DATABASE_URL`, never from a laptop.

## Consequence

The 119th H.R. 1 reads "One Big Beautiful Bill Act" and the 118th H.R. 1 "Lower Energy Costs
Act" once the re-normalize runs (fixtures `services/ingest/tests/fixtures/k327/`, tests
`services/ingest/tests/test_k327_short_titles.py`). New and re-fetched bills take the rule at
once. The command is reusable for any later fix to the BILLSTATUS parser that should reach
stored bills quietly, though today it rewrites only bills whose short title changes.
