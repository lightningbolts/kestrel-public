# 0969 Comparing the law has a weekly limit by plan, in whole comparisons

- **Task:** K-1193
- **Date:** 2026-12-27
- **Changes:** decision 0940 (300 calls a day for everyone) and, for this route only, AGENTS.md rule 18's daily limit.

## Context

Comparing the law on a topic was limited to 300 calls to the reader's own AI model in 24 hours, the same on every plan. One comparison of 42 states takes 53 to 129 calls, so the limit was about two comparisons, and one could stop half-way through. Nothing told the reader so. The owner said the limit should depend on the plan, that a count of requests misleads customers, and that it should run over a rolling week.

The calls are paid for by the reader's own AI provider. What a comparison costs Kestrel is about four minutes of database time.

## Decision

- The limit counts whole comparisons begun in any 7 days, by the best plan among the workspaces a person belongs to as a member, as decision 0760 does: Free 20, Advocate 40, Team 100, Firm 300.
- `app.topic_law_runs` holds one row for each comparison a person begins. Going on with one is not counted again for 90 days, after which its states are read anew. A new format of the comparison is a new comparison.
- One comparison may make 300 calls, about twice the most it can need, so a fault cannot run up a reader's bill. Past that, going on begins a new one.
- The page tells the limit in comparisons only. Requests are named only as what the reader's own AI provider will count.

## Consequence

A comparison that has begun is never cut off by the weekly limit. A topic the model refuses still counts as one. Changing a plan's number means changing `LAW_WEEKLY` and this decision. Comparisons made before this change are not counted.
