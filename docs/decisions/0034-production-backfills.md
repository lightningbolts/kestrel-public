# 0034 Running the K-03 and K-04 backfills on the worker server

## Context

Production started its cron runners before any history was loaded. The K-04 command
(`python -m kestrel_ingest.backfill`) stored raw payloads only in a local directory, although
rule 3 says every payload goes to R2 first. The K-03 Open States backfill loaded every session in
the dump, back to the first years Open States holds. There was also no staging database on the
worker server for the restore, and no `aws` CLI there for the dump's upload to R2.

The owner asked for history from 2024 on.

## Decision

- **R2 for K-04.** With `R2_ACCOUNT_ID` set, as on the worker server (the live runners' rule), the K-04 command stores
  payloads in the R2 bucket the live runners use, under the same keys as the local directory.
  Locally it still uses `KESTREL_RAW_DIR`.
- **`--since` for K-03.** `python -m kestrel_ingest.openstates.backfill --since 2024` loads only
  the sessions that run into 2024 or later, so a 2023-2024 biennium is kept. For Congress the
  same cut is the 118th Congress (2023-2024) and the 119th.
- **Staging on the worker.** `infra/docker-compose.worker.yml` has a `staging` Postgres 17
  service, under the `staging` profile, bound to 127.0.0.1:5433, with its data in
  `/var/lib/kestrel/staging-pg`. Its password is `STAGING_POSTGRES_PASSWORD` in worker.env.
  `STAGING_DATABASE_URL` points at it with `sslmode=disable`, since it never leaves the host. It
  is started by hand for a restore, with `--env-file /etc/kestrel/worker.env` so compose reads
  the password, and can be stopped afterward. It is never production. It runs
  `postgis/postgis:17-3.6` (the base of `infra/postgres`), because Open States tables have
  geometry columns, and the restore creates the extensions the schema dump lists.
- **aws CLI.** `restore-dump.sh` uses `aws` if it is installed, else `uv tool run --from awscli aws` (the worker has `uv` but no `uvx`)
  (Apache-2.0, run as a tool, not a project dependency). The upload needs multipart, since the
  dump is over R2's 5 GB single-upload limit.
- **Schema dump.** The monthly dump holds only table data (41 TABLE DATA entries, no table
  definitions), so a restore of it alone fails. `restore-dump.sh` also fetches the same month's
  schema dump (https://data.openstates.org/postgres/schema/<YYYY-MM>-schema.pgdump), stores it in
  R2 next to the data dump, and restores in three passes: the opencivicdata tables, sequences, and
  defaults from the schema dump; the data from the monthly dump; then the primary keys and
  indexes from the schema dump. A dump that has its own table definitions needs no schema dump.
- **Who runs them.** These are one-time loads that write no events and no deliveries (rule 5).
  They run on the worker server, as decision 0004 already describes, at the owner's request.
  They are not migrations or deletes.

## Consequence

- The K-04 order still holds: TIGER districts, then legislators and people, then BILLSTATUS.
- A later `--since` run with an earlier year adds the older sessions. It writes no events, like
  any backfill.
- The staging copy takes several times the dump's 11 GB on the worker's disk.
