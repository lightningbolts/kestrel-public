# 0427 Roll-call members in Connecticut, Maryland and New Hampshire

- Date: 2026-12-01
- Task: K-356. Builds on decisions 0025 (held alerts), 0189 (the New Hampshire adapter), 0254
  (the Maryland adapter), 0259 and 0344 (the Connecticut adapter and its recheck rotation),
  0333 (repeated casts), 0432 (the Alabama recount this follows).

## Context

The completeness audit of 2026-12-01 found current-session floor roll calls with reported
counts and no member casts: the Connecticut Senate 129 of 824 (each `counts_match = false`,
counts like `{aye 24, nay 11, "not voting" 1}`), the Maryland House 272 of 3,294, and New
Hampshire's House 25 of 338 and Senate 16 of 105. No earlier decision says these gaps are
intended. Each was traced to a recorded roll call, fetched once on 2026-12-01 at the source's
pace with the rule 13 User-Agent.

### Connecticut: the Senate's absent mark

A Senate roll call PDF prints `A` before the district number of a member absent and not voting
(`Y  11 MARTIN M. LOONEY A   29 MAE FLEXER`). The parser read only Y, N and X (the House's
mark), so the absent member's name ran on into the cast before it, the casts fell short of 36,
and decision 0259's rule dropped them all. Every Senate roll call with an absent member was
stored this way; the House, which prints X, was not affected. Recorded: Senate roll calls 25
(SJ 16, three absent) and 175 (SJ 48, one absent). Of eight Senate PDFs sampled across 2026,
the two with an absent member failed, and both add up with the fix.

### Maryland: a stamp joined to the closing line

A reprinted tally sheet carries a "- COPY -" stamp. On some House sheets pypdf hands it over
joined to the closing line, as one segment: `COPY - * Indicates Vote Change`. The parser ended
the names only at a line that starts with `* Indicates Vote Change` or that is the stamp alone,
so it took this line for one more member under the last section (Excused (Absent)), and the
sheet failed its count. Of eighteen House sheets sampled across 2026, three (1049, 1050, 1400)
were stamped this way and failed; all eighteen add up with the fix. The Senate's stamped sheet
in the K-118 fixtures (1393) prints the stamp on its own line and was already read.

### New Hampshire: a Special Order dated as a notice

Read against the K-138 recording of the dump (2026-11-27), which shows the production numbers
exactly (House 25, Senate 16):

- **Three House roll calls, fixed here.** The Docket's rows for "Special Order next order of
  business" motions carry a roll call ("MF RC 151-180 03/11/2026  HJ 7"), but `acted_on` dates
  any row that starts with "Special Order" as a notice, the day it was entered. So the Docket's
  roll call did not meet the summary row of the day it was taken; it was stored with its totals
  only, and the summary row was stored again under its own key with the names. HB 1824 (roll
  call 150), HB 1704 (186) and HB 1708 (201).
- **Thirty-four roll calls on retained bills, not in the dump.** A bill retained from 2025 carries
  SessionYear 2026 on its 2025 rows (decision 0189), while `RollCallSummary.txt` and
  `RollCallHistory.txt` hold only the current year. House 19, Senate 15: HB 133, HB 208, SB 134,
  SB 71 and the rest of the Docket's 2025 roll calls. The General Court publishes their names on
  `gc.nh.gov/nhgcrollcalls/`, an ASP.NET form that posts back for each year and roll call; no
  Kestrel reader for it exists.
- **Three House roll calls the dump names no members for.** HB 1364 ("RC 151-180 03/12/2026
  HJ 7") and HB 1559 ("RC 156-195 03/12/2026 HJ 8") cite a roll call the summary files under
  another bill (roll calls 150 and 201, on HB 1824 and HB 1708); HB 1786's Docket row prints
  "RC 100-236" where the summary's roll call 148 says 100-235.
- **One Senate roll call that does not add up**, HB 1793 of May 14 (decision 0189): its positions
  list one yea too few. It stays `count_failed`.

## Decision

1. **Connecticut.** `A` is the Senate's absent and not voting mark, stored as `not_voting`, as X
   is. It is a mark only when a district number follows it, so a middle initial printed without
   its period stays in the name.
2. **Maryland.** A line that is the stamp joined to the closing line ends the names, as the
   closing line does.
3. **New Hampshire.** The Docket's roll calls first meet the summary rows of their own day, as
   before. Only then does a Docket row that met none take the summary row of the same chamber,
   bill and tally on the day its roll call text prints (`printed_day`, the first date after the
   tally). The vote then takes that day for its date and key, the key the summary row alone had:
   the stored named copy keeps its key and takes the Docket's motion, and the copy without casts,
   under the day it was entered, is removed. No action changes its date (rule 8), so no
   action is re-keyed. HB 1364, HB 1559 and HB 1786 are not matched to a roll call of another
   bill or another tally: they stay totals only.
4. **`--fill-casts` for each runner**, a `backfill` run (no events, no deliveries, rule 5) that
   makes no request to the source (rule 3) and has `--dry-run`:
   - **Connecticut** (`ct_cga/fill.py`) and **Maryland** (`md_mgaleg/fill.py`) read each stored
     roll call without casts from its stored PDF (Connecticut: the vote's own raw object;
     Maryland: the sheet stored under the vote's URL), parse it, and when it adds up add its casts
     with `commit.add_cast_rows`, link them by name, and count the vote again
     (`commit.recount_votes`), as decision 0432 does for Alabama. Connecticut also takes a filled
     roll call out of the live runner's recheck rotation (decision 0344). A cast added this way
     has no `source_member_id` (Connecticut's live writer sets it to the printed name); the
     next rewrite of the roll call from a changed PDF sets it.
   - **New Hampshire** (`nh_gencourt/fill.py`) reads the files the cursor names back from the raw
     store, parses them, and commits each bill that holds a roll call stored without casts and
     whose snapshot differs from the one last committed, then moves the cursor's digests. A poll
     commits only when a file changed, so without this the corrected bills would wait for the
     next change to the dump.
   A second run of any of them changes nothing: a filled roll call has casts, and New
   Hampshire's digests match.
5. **Held alerts stay held.** A roll call a live run announced (`vote.recorded`) while its casts
   were missing has its email and Slack deliveries held (decision 0025). `recount_votes`
   releases only a vote that announced nothing, so a filled Connecticut or Maryland roll call
   that was announced keeps `counts_match = false` and its hold for a person, and no old alert
   goes out. New Hampshire's named copies were never held: their casts already added up.

## How production gets corrected

No production read or write is part of this change. After the merge and deploy of the worker
image, on the worker server, each a dry run first:

```
uv run python -m kestrel_ingest.adapters.ct_cga.live --fill-casts --dry-run
uv run python -m kestrel_ingest.adapters.ct_cga.live --fill-casts
uv run python -m kestrel_ingest.adapters.md_mgaleg.live --fill-casts --dry-run
uv run python -m kestrel_ingest.adapters.md_mgaleg.live --fill-casts
uv run python -m kestrel_ingest.adapters.nh_gencourt.live --fill-casts --dry-run
uv run python -m kestrel_ingest.adapters.nh_gencourt.live --fill-casts
```

The dry runs print what would change: Connecticut and Maryland `votes_without_casts`,
`votes_filled` (expected near 129 and 272) and `votes_still_short`; New Hampshire
`bills_changed` (expected 3). A roll call still short after the fill is one these causes do
not explain and needs its own look. Run New Hampshire's fill while its runner is idle (both
write the cursor).

## Consequences

- Connecticut Senate and Maryland House roll calls name every member the PDF prints, live and
  stored; three New Hampshire roll calls are stored once, with names.
- **Follow-up:** a reader for `gc.nh.gov/nhgcrollcalls/` to name New Hampshire's 34 first-year
  roll calls on retained bills, a fetch path of its own (ASP.NET postbacks at the host's
  11-second crawl delay). Until then they keep their totals only.
- **For the owner to check, read-only:** the primary takes over another source's copy of the
  same roll call (decision 0014), and the take-over does not ask which copy has names. If Open
  States stored these 2025 roll calls with names, the adapter's totals-only copies replaced
  them. This counts such pairs:
  `select count(*) from core.votes o join core.votes p on p.id = o.replaced_by
  join core.bills b on b.id = p.bill_id where b.jurisdiction_id = 'ocd-jurisdiction/country:us/state:nh/government'
  and p.removed_at is null and exists (select 1 from core.vote_casts c where c.vote_id = o.id)
  and not exists (select 1 from core.vote_casts c where c.vote_id = p.id)`.
  A count above zero is a question for `commit._write_votes` (outside this task's files), not
  for a reader of the roll call site.
