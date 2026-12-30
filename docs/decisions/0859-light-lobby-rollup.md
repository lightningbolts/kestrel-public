# 0859 A light, resumable lobbying rollup, ready for every jurisdiction

- Date: 2026-12-22
- Task: K-957
- Amends: decision 0840, "Rollups"
- Amended by: decision 0861, "One place at a time" (fingerprints, digests and `MIN_HOURS` per place)

## Context

The K-939 rollup (decision 0840) computed every row in one transaction, in temp tables with
repeated `update` passes, and wrote about 2.4 GB of temp files. In production (a 2 GB Supabase
Small: `work_mem` 5 MB, `temp_buffers` 10 MB, `shared_buffers` 640 MB, a 2-minute
`statement_timeout`) it failed after 6 minutes 15 seconds, when `update n_lobby_org_periods ... set
bills` passed the statement limit. A failure lost the whole pass, and so did every later try. More
states will write `core.lobby_reports` soon, and the code knew only Washington.

## Decision

### How a refresh runs

`kestrel_ingest.lobbying.rollups.refresh` keeps the six tables, their keys and every counting rule
of decision 0840. What changes is how it gets there:

1. **Its own session.** A loader calls `refresh_quietly(source=(jurisdiction, adapter))`, which
   registers the source and opens its own session connection (`connect(session=True)`), because
   temp tables must outlive a commit and a loader's connection may be on the transaction pooler.
   The rollup takes a session advisory lock with `pg_try_advisory_lock`; when another rollup holds
   it, it says so and returns. It sets `temp_buffers` (32 MB, before the session's first temp
   table), `work_mem` 32 MB, `statement_timeout` 5 minutes and `lock_timeout` 5 seconds for its
   session, and resets them at the end. The module run by hand does the same.
2. **A fingerprint per source in front.** It compares a
   cheap fingerprint per source (row counts, the newest `changed_at`, and sums over the columns a
   loader changes without moving `changed_at`: org links and merges, bill links, a mention's
   bill, issue labels, the raw object behind a row, `filer_key`) and one for what the sources
   share (orgs and bill links) with the last finished run's. When none moved it stops: an hourly
   load with nothing new costs about a second. `MIN_HOURS` (20) stays as decision 0840 set it,
   except that a source no finished run has rolled up yet does not wait: a newly loaded state's
   pages fill at once. Each source's read time is taken in the snapshot and written only when
   nothing moved or once every row is, so a stopped run never leaves a page stating a newer read
   time than its figures have. Until a source's first rollup finishes, its read time is null and
   the pages say its totals are not ready, not that there are no reports.
3. **One snapshot of narrow rows.** In one repeatable-read transaction it copies the rows it reads
   into temp tables, only the columns used: the latest filing of each federal report key (with
   the subcontract flag in the same statement), each state's current report rows (with the
   subcontract flag and the counted figure), the employer totals, the state report links, and a
   hash per federal filing over its row, its activities and the bills they name. Activities,
   mentions and activity lobbyists are not copied; a batch reads them through their indexes.
4. **A digest per key.** `core.lobby_rollup_digests (kind, key, digest)` holds one digest per
   organization (`org`, a `core.orgs` id) and per filer (`filer`, a `filer_key`): the md5 of
   `ROLLUP_VERSION`, the sum of `hashtextextended(row::text, 0)` over every derived row that feeds
   that key's output, and their count. Derived rows rather than raw ones, so every input that can
   change an output is in it, and only those: the canonical org and its name after merges, a
   report's subcontract flag and the firm status of its client that quarter, the L-3 years, the
   employment contractor flag, the issue labels, the bill links and mentions, covered positions
   and lobbyist names, the read times shown. A key whose digest equals the stored one is
   skipped. A key with rows or a stored digest but no input left has its rows and digest
   deleted. `--force` recomputes every key, and a new `ROLLUP_VERSION` makes every digest new.
5. **Committed batches.** The keys to recompute are taken 1,500 at a time, organizations then
   filers. Each batch builds each output row in one `insert` with joined aggregates (no `update`
   pass over a temp table), writes only the rows that differ and deletes its keys' rows that are
   gone (one statement per table), writes its keys' digests, and commits. An organization's
   period, bill and summary rows change together. A run stopped after batch k leaves correct rows
   and digests for those k batches, and the next run, finding their digests equal, does the rest.
   A failed batch is logged by number (`org batch 3 of 24 failed: ...`) and never fails the load.
6. **Jurisdiction rows last**, from one grouped pass per jurisdiction over the copied rows, and
   what changed in a federal quarter from the org rows just written. The pass runs whenever an
   input moved: a state row with neither an org nor a filer has no key to say so. Each run
   prints one line: the sources that moved, the keys recomputed and skipped, batches, rows
   written, seconds per phase and the slowest statement.

A batch reads the activity tables after the snapshot. A filing changed in between also changes its
digest, so the next run recomputes whatever read it; the rows are never left wrong.

A run counts itself in the cursor when it starts and clears the count when it finishes. After
three runs in a row that stopped early, a load tries once in `MIN_HOURS` instead of every hour. A
run after a stopped one never takes the "unchanged" shortcut. The rollup refuses a connection on
the transaction pooler, where its lock and temporary tables would not hold.

### Every jurisdiction

`core.lobby_sources` is the list of sources: each loader registers its row. The federal source
(`core.jurisdictions.kind = 'federal'`) is rolled up from the LDA tables by quarter, as before.
Every other source is rolled up from its own `core.lobby_reports` rows by calendar year:

- `core.lobby_reports.filer_key` (new, nullable, no default, so no table rewrite) names the
  filer's page; without one the key is `'pdc-' || filer_pdc_id`. A key always starts with its
  state's code (`or-123`), added when missing, so two states' filers never share a page.
- `basis` is `pdc-l2` for the PDC source and `state-reports` for any other (the CHECK allows it).
  A state's filing list says `L-2` only for the PDC.
- The subcontractor rule applies where the state has `lobby_employments` rows, the L-3 total
  where it has `lobby_employer_years` rows; both are matched within the state.
- A report without a report number counts as its own report.
- The short key in `bill_counts`, issues, agencies and filings (`'us'`, `'wa'`, `'or'`) comes
  from `core.jurisdictions.abbr`.
- Every grouping includes the jurisdiction, so one state's money never adds into another's.

The web app reads the same tables. While a registered source has no finished rollup (its
`read_at` is null), the lobbying pages say its totals are not ready, never that no reports exist.

### The Washington load keeps its place in the queue

The daily PDC load runs in the worker's catch-up lane, whose two slots are often held for hours.
It gave up after 50 minutes and so skipped the day on 6 of the 7 days to 2026-12-22. Its cron
line now sets `KC_WAIT=82800`, so it waits up to 23 hours. The archbox stand-in units had the
same setting. A waiting job holds no database connection, and its own lock keeps it to one.

### Proof

`tests/test_k957_oracle.py` keeps the K-939 code verbatim. On the hand-built K-939 seed, on a
synthetic set (`tests/test_k957_synthetic.py`) and on the recorded LDA and PDC fixtures, all six
tables equal its rows, compared as text. Then 21 kinds of change (report amounts, added and
removed reports, a report relinked, filings added, amended and deleted, activities, lobbyists and
positions, lobbyist names, mention and link relinks and deletions, L-3 years, contractor flags,
firm status, merges, unmerges, renames, issue labels, read times, client and registrant relinks,
`self_select`) each give the oracle's rows again while most keys are skipped.

## Consequence

- Measured on 2026-12-22 on a separate Postgres 17 container limited to production's settings
  (2 CPUs, 2 GB, `shared_buffers` 640 MB, `work_mem` 5 MB, `temp_buffers` 10 MB, a 2-minute role
  default `statement_timeout`), with synthetic rows at production counts, on a shared 24-core host
  at a load average of 14 to 30. Temp bytes are the `pg_stat_database.temp_bytes` written.

  | Case | K-939 | K-957 |
  | --- | --- | --- |
  | (a) first run | 121 s, 3.0 GB temp, slowest statement 29.7 s, 1,142,049 rows | 181 s, 0.57 GB temp, slowest 5.9 s, 1,142,049 rows and 69,415 digests, in 47 commits |
  | (b) unchanged inputs | 0.7 s, nothing written | 1.3 s, nothing written |
  | (b2) a load that rewrote rows with the same content | a full pass, as (c) | 25 s, 0.18 GB temp, nothing written |
  | (c) 200 new filings | 120 to 141 s, 3.1 GB temp, 390 rows | 32 s, 0.35 GB temp, 390 rows and 1,595 digests |

  The first run is slower than K-939's single pass, because it works key by key in committed
  batches; it runs once, and again only on `--force` or a new `ROLLUP_VERSION`. Every later run
  costs what changed. The synthetic copy did not reproduce production's failure: on it the K-939
  pass stayed under the 2-minute limit (its slowest statement took 30 to 48 seconds), so
  production's rows weigh more than the synthetic ones, and these figures are a lower bound.
- The pages read the same tables. A first run after this change recomputes every key once.
- `core.lobby_rollup_digests` is derived; deleting it costs one full run.
- A new state needs only its loader: write `core.lobby_reports` with `filer_key`, and call
  `refresh_quietly(source=(jurisdiction, adapter))`.
