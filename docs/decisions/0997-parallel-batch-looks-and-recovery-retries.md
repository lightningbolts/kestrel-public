# 0997: Parallel batch first looks, straggler recovery retries, and universal actor nouns

- **Date:** 2026-12-28
- **Task:** K-1229
- **Changes:** decisions 0990 and 0992 (`LOOKS_AT_ONCE`, client recovery passes in `compareLaw`, and `GENERIC_ACTORS`).

## Context

Live `l14` runs across 42 held state codes on both `AI` and `energy` showed two operational gaps and one remaining scope pattern:

1. **Batch latency:** In "Use less AI quota" mode (`TOGETHER = 5`), `LOOKS_AT_ONCE = 3` forced every 5-state batch to run Look 1 in two serial LLM waves (`3` + `2`) before Look 2 could start, adding unnecessary wall-clock latency with no accuracy benefit.
2. **Straggler states requiring manual reruns:** Individual states (`Colorado` on `AI`, `Maine`/`Michigan` on `energy`) failed on a transient provider or network error and again on the single immediate retry pass, forcing the user to click **Compare again** to finish the last 1–2 states.
3. **Universal actor nouns in `scope.ts`:** Live `energy` comparisons demoted statewide rules phrased as `"For any purchaser"`, `"For an applicant"`, and `"For any person, corporation, or other entity"` because `GENERIC_ACTORS` only listed `operator`, `provider`, `entity`, `agent`, and `user`.

## Decision

1. **Match batch `LOOKS_AT_ONCE` to `TOGETHER` (5) while keeping `SAMPLES_AT_ONCE = 3`:** All 5 states in a batch run Look 1 in a single parallel wave with identical prompts, checks, and serialized DB claim/finish writes (`inTurn`), while planning evidence sampling stays at 3 concurrent DB reads.
2. **Second recovery pass for transient failures in `compareLaw()`:** All failed states still get one immediate single-state retry; states whose failure is transient (`provider_error` or network/HTTP 5xx) get a second recovery pass after a 3-second backoff wait, stopping immediately on abort or fatal errors without triggering unnecessary rate-limit waits.
3. **Broaden universal actors conservatively:** Add `applicant` and `purchaser` (singular/plural) to `GENERIC_ACTORS` and match statutory catch-all phrases (`"any person, corporation, or other entity"`) explicitly without making `"businesses"` globally generic, while keeping `LAW_VERSION` at `l14` so completed `l14` comparisons remain valid.

## Consequence

Batch comparisons finish Look 1 in one wave instead of two with zero loss in verification rigor, transient single-state failures recover automatically on the first run, and future comparisons do not demote universal actor phrasing.
