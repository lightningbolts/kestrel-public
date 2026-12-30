# 0154 Statistics for the bill-number search expression

## Context

Decision 0148 added `bills_identifier_compact`, a partial index on `upper(replace(identifier, ' ', ''))` for live bills, so a word search could combine indexes instead of reading every bill. After it shipped (2026-11-26), searches on the live site still took 47 to 60 seconds.

The planner never reads expression statistics from a partial index. Even after `analyze core.bills`, it assumed half a percent of all bills (about 2,500) matched a typed bill number, where "hb 2210" matches 24. With that guess it read `bills_list_latest` in date order and filtered, expecting to fill a 50-bill page early. A search that matches fewer bills than a page read every bill instead. The same query with an accurate estimate runs in about 0.14 seconds.

## Decision

Migration `k103_bill_identifier_stats` adds `core.bills_identifier_compact_stats`, extended statistics on the same expression, and analyzes `core.bills` so they exist at once. A web test checks that the statistics cover exactly the expression the bill list sends.

## Consequence

- The planner estimates a typed bill number at a few rows and combines the search indexes for every word search.
- Autovacuum keeps the statistics fresh with the table's other statistics. Nothing else writes them.
- If the bill-number expression ever changes, the statistics and the index must change with it, and the test fails until they do.
