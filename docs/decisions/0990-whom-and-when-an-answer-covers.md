# 0990: Say whom and when each law answer covers

- **Date:** 2026-12-28
- **Task:** K-1221
- **Changes:** decisions 0981 and 0986 (how answers read from state law are checked, settled, counted, and shown).

## Context

Answers read from state law were often true only for a narrow group (one trade, agency, or program), started on a future date or had expired, carried an amount outside their own answer's range, or rested on a quote that did not state the answer by itself.

An earlier draft (`k-1218-who-a-rule-covers`) tried to avoid extra calls by skipping Look 1 retries on range/says failures and only sending Look 1 vs Look 2 scope disagreements (`scope: "unsure"`) to Look 3 when an unrelated question or batched state happened to trigger Look 3. That made results depend on batching, silently dropped range failures without retry, left ~26 general rules per set stuck in `doubtful` limbo (losing 20–31% of valid answers), matched cross-question scope propagation by `cite` alone without state, and left `LAW_VERSION` at `l11`, mixing checked and unchecked states inside one comparison.

## Decision

1. **Whom.** Each look reports `covers: "all"` or `"some"` (with `who` and exact `limit` words from the section, heading, or place line). Code verifies the limit words against the section and its place line. Two looks must agree; a 1-vs-1 disagreement (`scope: "unsure"`) is sent **deterministically** to Look 3 so a 2-vs-1 consensus resolves general rules instead of stranding them in `doubtful` limbo.
2. **State-scoped cross-question check.** In `secondSaid()`, propagating a section's narrow `scope: "some"` across questions checks both `place` (state) and `cite`, preventing cross-state contamination in batched `fewer` runs.
3. **When.** Effective and expiration dates (`Month DD, YYYY`, ISO `YYYY-MM-DD`, numeric `MM/DD/YYYY`, and `Month YYYY`) are parsed in code from quotes or verified `when` words and evaluated live on the day the page is rendered (`today`). Formula-adjusted amounts (`adjusts: true`) count only when a rise stays inside the answer's range (e.g., `"$20 or higher"`).
4. **Ranges and quotes that say it.** `offRange()` rejects clearly out-of-range dollar, percent, hour-per-period, or day-per-period amounts (including compound spelled numbers like `"two hundred fifty dollars"`) and quotes that name no amount at all. Look 1 retries `range` and `says` failures just like other check failures, and Look 2's `says: "no"` routes deterministically to Look 3.
5. **Counting, UI, and versioning.** Only general rules in force set a state's map color, count, and overall score. Narrow, dated, and doubtful rules are shown clearly underneath with their cite, quote, and limiting words (`No general rule found`, `Not confirmed that it covers all`, `No rule in force found`), and exposed to the assistant via `other_rules`. `LAW_VERSION` bumps to `l12`, with `l11` kept in `OLDER_LAW_VERSIONS` so live `l11` comparisons stay visible with "Compare again" until `l12` finishes reading every state.

## Consequence

- Narrow, future, expired, and out-of-range rules no longer masquerade as a state's general law in force.
- Results are deterministic regardless of whether states are read one at a time or in 5-state batches, and general rules where Look 1 and Look 2 disagree on scope are resolved by Look 3 rather than silently dropped.
- Existing `l11` comparisons remain visible without mixing unchecked `l11` states with `l12` states.
