# 0148 Bill counts kept ahead of time, and an index for a typed bill number

## Context

The owner wants every page to load in under 2 seconds, and under 1 second where it can. On production, `/bills` with no cached copy took 4.6 seconds. `pg_stat_statements` showed why:

- The pager's total, `countBills` with no filter, counted every bill: 8.7 seconds on average.
- The bill-type menu, `billTypesWithBills`, read every bill's classification: 2.2 seconds.
- A word search read the whole bills table (2.6 seconds in one trace). A search is "the words match, or the bill number matches". The bill-number arm was `replace(identifier, ' ', '') ilike replace($1, ' ', '')`, which no index serves. Postgres can combine indexes for an `or` only when every arm has one, so it read every bill instead of using the search index. On the live site a search for "hb 2210" took 49 seconds and "orchard pollinator" took 4.1 seconds. The same list query without the unindexed arm ran in 0.11 seconds, combining `bills_search` and `bills_base_number`.

The database has 256 MB of shared buffers for about 11 GB of data, so a full read of `core.bills` (1.5 GB) comes from disk each time.

AGENTS.md rule 25 says dashboards read precomputed tables. The spec says nothing about the bill list's totals.

## Decision

1. Migration 0028 adds `ml.bill_counts`: one row per session with its live bill count and the sorted set of its bill types. The dashboards job (`kestrel_ml.dashboards`) rewrites a legislature's rows whenever it recounts that legislature. It also recounts a legislature that has bills but no rows yet, so the first run after the deploy fills the table.
2. The web app reads `ml.bill_counts` for the bill-type menu, for the session menu's counts, and for the total of a list chosen only by legislature or session. It counts the bills live as before when there are no rows (a new legislature, or a fresh database). A list with any other filter (words, chamber, type, stage, topic, subject, sponsor, dates) still counts live, because those counts can't be kept ahead of time for every combination.
3. Migration 0028 adds `bills_identifier_compact` on `upper(replace(identifier, ' ', ''))` for live bills. Both bill-number matches (`billListWhere` and `billSearchSql`) now compare `upper(replace(identifier, ' ', '')) = upper(replace($1, ' ', ''))`. That matches the same strings the `ilike` did when the search text holds no `%` or `_`. Those two characters were never meant as wildcards.

## Consequence

- The unfiltered `/bills` page no longer reads every bill. A word search can combine the search index with the bill-number index.
- A legislature-only total can lag the bills by up to an hour, until the next dashboards run. The bill rows on the page are always live. The total is a pager figure, and the dashboards already lag the same way.
- `ml.bill_counts` is written only by `kestrel_ml` (rule 2). The web role can only read it.
- Member and vote pages needed no change. Measured one at a time on production (2026-11-26), their queries took 0.04 to 0.5 seconds, and the pages loaded in 0.3 to 1.4 seconds. Their multi-second averages in `pg_stat_statements` came from moments when the database was stalled by backfill writes, when even a one-row read of `core.people` took seconds.
