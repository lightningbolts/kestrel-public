# 0994: Rare words in law headings use the heading index

- **Date:** 2026-12-28
- **Task:** K-1226
- **Changes:** decision 0897's statutes point (the heading branch hid the jurisdiction behind an expression).

## Context

Most site searches took 4 to 5 seconds, and a made-up word was among the slowest. The law group looked for headings with `limit 6` in the same select as the word match. Postgres guesses thousands of matches for any word prefix, so it expected six to turn up early and read `core.statute_nodes` in order. A rare word has none, so it read towards all 1.8 M rows, was stopped at the search's 3 s limit, and the law group was dropped. Decision 0897 had kept the planner off the jurisdiction index; it then chose a sequential scan instead.

## Decision

The heading matches are a `materialized` CTE with no limit inside; the limit is on the read of the CTE. The planner costs the whole match and takes `statute_search_heading`, and Postgres still reads the CTE only until the outer limit is met. The jurisdiction is written plainly again, with or without a state.

## Consequence

On production, as measured in SQL: "boeing", "pfizer", "microsoft" and a made-up word take 20 to 110 ms instead of 3 s; "hospital" 40 ms, "tax" 75 ms, "definitions" 150 ms. A limit on a rare match belongs outside a materialized CTE, or after an `order by`, as the rule headings do (decision 0897).
