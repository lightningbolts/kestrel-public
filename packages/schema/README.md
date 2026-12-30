# packages/schema

- `schema.sql` is the full database schema and the source of truth for spec section 4.
- `tests/schema_test.sql` checks the rules the schema promises: bill identity, event deduplication, repeated actions, role overlap, workspace isolation, the client guest boundary, the pipeline panel boundary, the append-only audit log, audit actor checks, plan changes, delivery updates, `set_config` scope, invitations (single use and email match), `uuid_v7`, the sign-in, workspace creation, and invitation page functions, the bot tables and sender lookup (K-78), and the bring-your-own-model answers and log (K-700).
- `tests/owner_setup.sql` moves the row-level security helpers to an owner that is not a superuser.

Run them against an empty Postgres 17 database (16 also works) with PostGIS, pgvector, and pg_partman installed. Run the tests twice: once as a superuser, and once after `tests/owner_setup.sql`, which moves the row-level security helpers to an owner that is not a superuser. A superuser skips row-level security, so only the second run proves the policies work.

```
createdb kestrel_test
psql -v ON_ERROR_STOP=1 -d kestrel_test -f schema.sql
psql -v ON_ERROR_STOP=1 -d kestrel_test -f tests/schema_test.sql
psql -v ON_ERROR_STOP=1 -d kestrel_test -f tests/owner_setup.sql
psql -v ON_ERROR_STOP=1 -d kestrel_test -f tests/schema_test.sql
```

## Migrations

- `alembic/` owns `core`, `ingest`, `ml`, the roles, and their grants. Each revision is a `.py` stub and a `.sql` file of the same name.
- A new Alembic revision's id is `k<task>_<slug>`, for example `k158_task_status`: the task number keeps it unique without asking anyone, and it must fit in 32 characters (`alembic_version.version_num`). Name the files `<id>.py` and `<id>.sql`, copy the stub from the newest revision, and set `down_revision` to the head of main (`uv run alembic -c alembic.ini heads`). Alembic orders revisions by `down_revision`, never by file name. If another migration reaches main first, change only your `down_revision` to its id. The ids `0001` to `0028` and the older `k…` ids stay as they are: production's `alembic_version` names them. `make check-migrations` (part of `make check`) fails unless the ids are unique, every `down_revision` exists, and the history has one base and one head. On a pull request CI also compares open pull requests (`scripts/checks/migration_collisions.py`). See `docs/decisions/0153-conflict-proof-migrations-and-task-status.md`.
- Drizzle migrations keep drizzle-kit's numbers (`0012_...`): drizzle-kit names them and orders them by `meta/_journal.json`, so two at once already conflict in the journal, and the collision check catches the rest.
- `drizzle/` owns `app`: tables, row-level security, and app grants. Drizzle runs after Alembic.
- `make migrate` applies both to the local database. Every migration must also update `schema.sql`. `make schema-drift` builds one database from each and fails on any difference, and `make test` runs it. See `docs/decisions/0002-k02-migrations-and-bill-identity.md`.
- `src/app.ts` holds the Drizzle models for `app`, with every constraint and index named as Postgres named it. `src/core.ts` holds read-only models for the `core` columns the web app reads; drizzle-kit ignores them. Change a table by editing `src/app.ts`, then run `DATABASE_URL=... pnpm exec drizzle-kit generate`, then add any row-level security by hand to the generated SQL and copy the change into `schema.sql`. Policies and functions are hand-written SQL (`drizzle-kit generate --custom`). `make check-drizzle` (part of `make test`) fails when the models, the latest snapshot, and the database disagree. See `docs/decisions/0006-k09-web-auth-and-workspaces.md`.
