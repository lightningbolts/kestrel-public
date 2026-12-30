# 0972: Answers that are rules, told apart by what they cover

- **Date:** 2026-12-27
- **Task:** K-1197

## Context

The first run of version `l7` compared energy in 14 states and was stopped. Gemini's plan offered "No state limit on local restrictions" and "No restriction on local fuel bans", though it was told never to, and the check of the words missed both. Kentucky got one of them, wrongly. The prompt also asked for answers with "no gap", which calls for one that stands for nothing.

Five states (Colorado, Connecticut, D.C., Hawaii, Illinois) had their solar law found and quoted, and then left out. The likely cause is the answers, "Limits on some local or association rules" and "Broad protection", which do not say where a law on associations alone belongs. What the second look said was not kept, so this could not be checked.

## Decision

- The prompt says that a scale starts at the least a state with a rule can have. A plan may still write an answer for nothing, marked `"absent": true`, and code takes it out. The check of the words now also knows limits, restrictions, requirements and standards.
- Labels name what sets an answer apart, such as who it covers. A plan whose labels use words of degree, such as broad or some, is asked for once more, in the one repeat it already had.
- What the two looks said is stored beside an answer that was not confirmed. It is not shown.
- The stored version is now `l8`. `l7` is not shown as an older comparison: only part of one was made.

## Consequence

- A plan may still use words of degree after the repeat. It is kept, since a poor question is better than none.
- The next run shows whether the two looks differ on the degree or on whether the law answers at all.
