# 0921 Warn once when a day's database downloads pass 5 GB

- Date: 2026-12-25
- Task: K-1053
- Builds on: decisions 0804 (health channels), 0808 (index-bound monitoring), 0917 (`db_bytes_received`)
- Amends: decision 0806 (which messages the health channels send)

## Context

Supabase bills every byte the database sends. The plan includes 250 GB a month and has a spend cap,
and December passed it. The owner asked for under 5 GB a day and a warning when a day passes it.
Since K-1050 each run stores the bytes its connection received as `db_bytes_received` in
`ingest.runs.counts`, but nothing adds them up.

## Decision

- **It is part of the health check.** Once an hour, `kestrel_ingest.health` adds up
  `db_bytes_received` for the runs that finished in the last 24 hours, of every kind. There is no new
  job, table, dependency, channel or migration.
- **Above the limit it warns once.** It opens one `ingest.health_incidents` row with adapter
  `daily-downloads` and reason `failing`. `failing` is a value the column already allows; a value of
  its own would need a migration for a word nobody reads. The message goes through decision 0804's
  channels, with their order, fallback, retries and email key. It is always its own message, never
  joined to an outage.
- **It clears without a message.** At or below four fifths of the limit (4 GB by default) the next
  measurement closes the row, so a total that hovers at the limit warns once. There is no recovery message, because a lower total needs no action and decision 0806 cut the health
  emails to those that do. A later rise opens a new row and warns again.
- **The limit is one setting.** `HEALTH_DAILY_DOWNLOAD_LIMIT_GB`, 5 by default, where 1 GB is
  1000^3 bytes. A value that is not a number above 0 is logged and 5 is used.
- **The message** gives the total, the limit and the five adapters that downloaded most. It says how
  many runs of the window recorded no size, if any did, and that it leaves out the website's reads
  and the jobs that keep no run log.
- **Once an hour, not every five minutes.** The time of the last measurement is a row in
  `ingest.cursors` (`daily-downloads`), saved before the query runs, so a query that fails is tried
  again in an hour and not at every check. A failed measurement is logged and makes the check exit 1.
  It does not stop an outage alert.
- **The query is bound by `runs_finished`.** It filters on `finished_at` only, because a filter on
  `started_at` alone timed out on about 875,000 rows. It reads `counts` only for the window's rows,
  adds them up in SQL and returns at most five rows.

## Consequence

- The figure is lower than Supabase's own. It leaves out the website, runs that recorded no size,
  and commands with no run row. Those include `statutes links`, which prints its bytes to its log,
  the alert sender, the benchmark rollup, the reports and the `kestrel_ml` jobs. The Supabase usage page
  stays the number that is billed.
- A run counts in the hour it finishes, with all its bytes, so a long run counts late.
- Measured on production on 2026-12-25: the query read 60,589 runs through `runs_finished` in 1.6 s,
  and the 24 hours held 2.07 GB, with 25 runs that recorded no size.
- The warning is not shown on `/health`: the web role cannot read incidents.
