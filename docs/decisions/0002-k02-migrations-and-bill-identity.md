# 0002 Migration split, drift check, and bill identity for K-02

- Date: 2026-11-19
- Task: K-02

## Context

K-02 splits `packages/schema/schema.sql` into the first Alembic migration and the first Drizzle
migration, adds the drift and row-level security checks, schedules partition maintenance, and
adds the bill key and the Washington prefix parser. The spec leaves these points open:

1. Where the line between the two tools falls, since app tables reference core tables and the
   grants section mixes schemas.
2. How Alembic runs raw SQL. The repo uses pg8000, not psycopg (decision 0001).
3. How Drizzle gets a first migration that matches `schema.sql` exactly. drizzle-kit
   generates its own constraint names and cannot express the row-level security helper
   functions.
4. How the daily `call partman.run_maintenance_proc();` runs on each host.
5. Rule 6 names the key as jurisdiction, two-year session, chamber, and base number, but
   `schema.sql` (higher in the source order) makes `(session_id, bill_type, base_number)`
   unique.
6. Which time a naive timestamp from a source stands for.

The owner approved the four dependencies over 1 MB before the work began: alembic 1.20.1 and
SQLAlchemy 2.1.9 (MIT), drizzle-kit 0.31.11 (MIT), and drizzle-orm 0.45.4 (Apache-2.0).

## Decision

1. **Alembic revision 0001** (`packages/schema/alembic/versions/0001_baseline.sql`) holds
   `schema.sql` sections 0 to 10 (extensions, all five schemas, roles, `uuid_v7`, ingest,
   core, ml), the grants on os, ingest, core, and ml, and the two `bypassrls` lines.
   **Drizzle migration 0000** (`packages/schema/drizzle/0000_app_baseline.sql`) holds
   sections 11 to 15 (app tables, helper functions, row-level security) and the app grants.
   Alembic always runs first. Both files are line ranges of `schema.sql`, copied unchanged,
   with one exception: the default-privileges line for sequences in `core, ingest, app` is
   split into one line per tool. If the app part ran in Alembic, before Drizzle creates the
   app tables, `kestrel_normalizer` would get usage on the app sequences, which `schema.sql`
   does not grant. The drift check catches this.
2. Each Alembic revision is a `.py` stub plus a `.sql` file of the same name. The stub sends
   the file through pg8000's simple query protocol inside the migration's transaction
   (`alembic/sqlfile.py`). There is no SQLAlchemy model metadata and no autogenerate.
   Downgrades raise: migrations only go forward.
3. Drizzle migration 0000 is hand-written SQL with a `_journal.json` entry and no snapshot,
   applied by `drizzle-kit migrate`. K-09 writes the TypeScript models. Before it generates
   the next migration with drizzle-kit, K-09 has to make drizzle-kit's snapshot match the
   database, for example with `drizzle-kit pull`, and confirm that the generated SQL keeps
   Postgres's default constraint names.
4. **Drift check** (`make schema-drift`, part of `make test`): builds one database from
   `schema.sql` and one from the migrations, then diffs `pg_dump --schema-only` for each,
   plus the `partman.part_config` rows. The tools' bookkeeping (`public.alembic_version`, the
   `drizzle` schema) is left out. Role attributes are cluster-wide, so the check cannot compare
   them. The schema tests also run on a database built from the migrations, in both modes.
5. **Row-level security check** (`scripts/checks/rls.py`, part of `make test` because it needs
   a migrated database): every table in `app` must have row-level security on and at least
   one policy. Two tables are exempt because they hold no workspace data, as the comment in
   `schema.sql` section 16 says: `email_suppressions` and `stripe_events`. A new exemption
   needs the owner's approval.
6. **Partition maintenance.** Alembic revision 0002 schedules
   `call partman.run_maintenance_proc()` daily at 03:17 UTC with pg_cron, but only when the
   host preloads pg_cron (Supabase). Otherwise it does nothing. The same block is in
   `schema.sql`. Elsewhere the worker's cron runs `python -m kestrel_ingest.maintenance`
   (`infra/cron/crontab`, `make partman-maintenance` locally). The job connects as the
   migration owner, because maintenance creates tables in `core`.
7. **Bill key** (`kestrel_ingest.identity.BillKey`): jurisdiction, numbering session
   identifier, chamber, bill type, and base number. The bill type follows `schema.sql`.
   Congress numbers each type on its own (H.R. 1 and H.Res. 1 are two bills). In Washington
   each chamber numbers all its measures from one sequence, so there the type adds nothing
   to rule 6. The Washington parser accepts `[n]E` (engrossed), then `[n]S` (substitute),
   then one of HB, HJM, HJR, HCR, HR, SB, SJM, SJR, SCR, SR, or SGA, then the number. It
   rejects anything else, so K-05 adds new types from real fixtures instead of guessing.
8. **Dates.** `kestrel_ingest.dates.legislative_date` rejects a naive time. An adapter whose
   source publishes local times with no offset attaches the jurisdiction's zone itself.
9. The local database healthcheck now uses TCP. On first boot, the image runs its init
   scripts on a server that listens only on the socket, then restarts it, so a socket check
   could report ready before the real server was up.

## Consequence

- Every change to `core`, `ingest`, or `ml` is a new Alembic revision. Every change to `app`
  is a new Drizzle migration. Both also update `schema.sql`, or the drift check fails.
- A local database loaded from `schema.sql` by K-01 has no Alembic history. `make migrate`
  stops on it and asks for `make db-reset db-up migrate`.
- K-25 should also confirm that pg_cron is preloaded on the Supabase project and that
  revision 0002 creates the `kestrel-partman-maintenance` job. If it is not preloaded, the
  worker's cron line has to run against Supabase instead.
- The bill parser covers Washington only. Congress and Open States identifiers get their own
  parsers in K-03 and K-04, and those return the same `BillKey`.

## Addendum: one local database per checkout

- `make db-up` now also runs the migrations, so a fresh or stale local database is current
  after one command. `make migrate` still works on its own and skips applied migrations.
- All checkouts on one machine share the Postgres container. Each git worktree sets
  `KESTREL_DB_NAME` (for example `kestrel_k05`), and every script and test uses that
  database, and names its scratch databases after it. Otherwise one branch's new migration
  would break another branch's `alembic upgrade` with an unknown revision.
- Roles belong to the whole cluster, so `scripts/db/cluster-lock.sh` makes migrations and
  schema loads from different checkouts take turns. Without the lock, two parallel runs fail
  with "tuple concurrently updated". Decision 0119 adds flock where the host has it.
