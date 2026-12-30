# 0011 K-14 Backups and restore test

- Date: 2026-11-20
- Task: K-14

## Context

Spec section 12 (Operations) asks for nightly database backups, kept for 30 days, with a restore test each month. K-14 narrows that to a nightly dump of the `app` schema to R2, because Supabase's daily backups (7 days on Pro) cover the rest. The database host is still undecided: Supabase, or Postgres on the worker server (decision 0007, spec section 14). The task cites spec section 19, which does not exist. The backup rule is in section 12. Some of the data cannot be rebuilt: `core` and `ingest` can be rebuilt from the raw payloads in R2 (rule 3), but `app` holds customers' lists, notes, positions, and drafts.

## Decision

1. **The job.** `python -m kestrel_ingest.backup` (`services/ingest/src/kestrel_ingest/backup/`) runs from the worker's cron through `infra/worker/run.sh`, every day at 10:23 UTC (2:23 AM Pacific).
   1. `pg_dump --format=custom --strict-names --schema=app --schema=drizzle` writes to a temporary file. `drizzle.__drizzle_migrations` is included so a restore knows which app migration the dump matches. The dump keeps owners, grants, policies, and the row-level security switches.
   2. `pg_restore --list` reads the file back. The job fails unless the file holds app tables, app table data, policies, `ROW SECURITY` entries, and the Drizzle journal. A broken or empty dump is never uploaded.
   3. The file goes to `R2_BACKUP_BUCKET` as `db/app-<UTC time>.dump`, with its SHA-256 in `x-amz-meta-sha256`. A HEAD request then confirms the stored size.
   4. Only after a good upload, dumps of the same scope older than `BACKUP_RETENTION_DAYS` (default 30) are deleted. The newest dump is never deleted, and no key the job did not write is touched. A failed run deletes nothing, so a run of failures never empties the bucket.
2. **Any Postgres host.** pg_dump takes the connection from `BACKUP_DATABASE_URL` (empty means `DATABASE_URL`) through `PG*` environment variables, so the password never shows in a process list. The role must be the tables' owner or have `BYPASSRLS`, because pg_dump refuses a table that row-level security would filter. On Supabase, use the direct connection or the session pooler, not the transaction pooler (port 6543). The worker needs the Postgres 17 client tools (`postgresql-client-17`). The client's major version must be at least the server's.
3. **No new dependency.** R2 is reached through its S3 API with a small client (`backup/s3.py`: PUT, GET, HEAD, DELETE, ListObjectsV2) signed by the existing standard-library SigV4 signer in `pipeline/raw_store.py`. The signer gained signed query strings for listing, and it is tested against the AWS documented list example. boto3 would be over 1 MB. `R2_ENDPOINT` lets the same code use another S3-compatible store. Uploads are single PUTs, so a dump can be at most 5 GiB. An `app` dump is far smaller. Multipart upload waits until a full-database backup needs it.
4. **Settings** (all in `.env.example`): `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_BACKUP_BUCKET`, optional `R2_ENDPOINT`, `BACKUP_DATABASE_URL`, `BACKUP_RETENTION_DAYS`, `BACKUP_SCOPE` (`app` or `full`), `BACKUP_PREFIX` (default `db/`), and `KESTREL_PG_DUMP` and `KESTREL_PG_RESTORE` (the commands, default `pg_dump` and `pg_restore`). Backups use their own bucket, not the raw payload bucket, so retention and access can differ. The bucket must not be public.
5. **Restore test** (`make restore-test`, also part of `make test`): `scripts/db/restore-test.sh` runs `scripts/db/restore_test.py`. It builds a source database from the migrations, adds two firms' workspace data (owner, editor, client guest, lists, notes, audit rows), and runs the real job against it. pg_dump runs in the local container (`scripts/db/pg-tool.sh`), and the upload goes to an in-process fake S3 server that checks every signature and already holds a 31-day-old and a 1-day-old dump. The test then fetches the newest dump (hash checked), restores it with `pg_restore --single-transaction` into a scratch database that holds everything except `app`, and checks:
   - Rows, policies, row-level security switches, table, column, and function grants, owners, sequences, and the Drizzle journal all match the source.
   - Each user sees exactly the rows they saw before the backup, and nothing of another workspace. With no user set, they see nothing.
   - `scripts/checks/rls.py` passes.
   - The web app's pooled RLS, workspace isolation, and client guest tests pass against the restored database.
   - `packages/schema/tests/schema_test.sql` passes as a superuser and after `tests/owner_setup.sql`.

   It also checks that the 31-day-old dump was pruned and the 1-day-old one kept. Restoring the dump without its grants (`--no-privileges`) makes the test fail, which shows that the comparison catches lost security settings.
6. **Restoring in production is manual.** No script restores into a shared database (AGENTS.md section 7, Safety). The procedure:
   1. Run `python -m kestrel_ingest.backup fetch app.dump`, which downloads the newest dump (or `--key`) and checks its SHA-256.
   2. Restore it into a scratch database that holds the rest of the schema (from the host's backup, or the migrations with `core` rebuilt), because app rows reference `core` bills.
   3. Use `pg_restore --single-transaction --exit-on-error -d <scratch> app.dump`.
   4. Check it, then swap or copy rows. If the roles on the new host differ, add `--no-owner --role=<migration owner>`.

## Consequence

- Customer data survives 30 days past any mistake, independent of the database host. Losing the worker server loses no backups.
- **A self-hosted database needs a full backup too.** If Postgres moves to the worker server, nothing covers `core`, `ingest`, `ml`, or `os`. `BACKUP_SCOPE=full` already dumps the whole database through the same job (`db/full-<time>.dump`), but it is not scheduled, its restore is not tested, and a full dump may pass the 5 GiB single-PUT limit once Open States data lands. Before moving off Supabase, add a second cron line with `BACKUP_SCOPE=full`, multipart upload, and a full restore test. Also consider WAL archiving for point-in-time recovery.
- The spec's monthly restore test against real backups is still an operator task: fetch last night's dump from R2 and run the procedure above on a scratch database. `make test` proves on every pull request that the dump and restore path keeps row-level security intact.
- Someone with Cloudflare access must create the `kestrel-backups` bucket and an R2 API token with Object Read and Write on that bucket only. They must also install `postgresql-client-17` on the worker server and add the settings to `/etc/kestrel/worker.env`. An R2 lifecycle rule (delete after about 35 days) is a useful safety net, but it must be longer than `BACKUP_RETENTION_DAYS`.
- Retention counts dumps by the time in the key. Changing `BACKUP_PREFIX` or `BACKUP_SCOPE` leaves the old dumps for manual cleanup.
