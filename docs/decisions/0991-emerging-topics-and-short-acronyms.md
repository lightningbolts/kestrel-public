# 0991: Accept statute-backed emerging topics and preserve short acronyms during planning

- **Date:** 2026-12-28
- **Task:** K-1223
- **Changes:** decision 0978 (when a planned comparison has enough law to publish, and how planning validates fits and terms).

## Context

Running "Compare again" on `AI` in production failed with `too_few` ("Too few states have law on the same questions about this topic"). A Codex (`gpt-6.3-astra`) audit of the planning and search pipeline found six compounding bugs:

1. `isEnough()` required at least two questions answered by ≥50% of sampled states (`isWide`) and gave zero credit to active emerging questions (`isLively`), blocking fast-moving topics like AI where 15–25 states have enacted statutes (2–4 of 10 sampled) and 40+ legislatures have active bills.
2. `phrases()`, `bears()`, and `topicCommon()` discarded 2–3 letter words including `"AI"` and `"EV"`.
3. `settlePrompt()` asked for 3-to-12-word fit quotes while `placeOf()` and `nearCopy()` rejected anything under 4 words, silently dropping valid 3-word fits.
4. `parsePlan()` validated fit quotes only against `passage.text` even though `<passage>` displays `passage.heading` right above it.
5. `planLaw()` overwrote `best` unconditionally, allowing a later retry to replace a passing plan with a failing one.
6. `alike()` matched two questions when either had an empty filtered vocabulary (`0 >= 0`).

## Decision

1. **Emerging acceptance path.** `isEnough()` accepts a plan when at least two kept questions are settled (`isWide`), **or** at least two kept questions are either settled or emerging (`isLively`) with enacted statutes in at least two sampled states. Topics with 0–1 sampled states are still refused.
2. **Short acronyms preserved.** `phrases()`, `bears()`, and `topicCommon()` keep non-stop 2–3 letter words such as `AI`, `EV`, `gas`, and `tax`.
3. **Fit validation aligned with prompt.** `settlePrompt()` asks for 4–12 words, while `bears()` accepts exact 3-word matches and checks both `passage.heading` and `passage.text`.
4. **Preserve passing plan and guard pooling.** `planLaw()` keeps the latest passing plan separately so retries never regress it to `too_few`; `alike()` requires non-empty vocabularies; and `asPolicyTopic()` strips leaked `"One plain sentence..."` placeholder help from older stored plans.

## Consequence

Active emerging topics like AI, drones, and data privacy can now be planned and compared instead of failing with `too_few`, while genuinely lawless topics remain refused.
