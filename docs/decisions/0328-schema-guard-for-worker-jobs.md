# 0328 Worker jobs wait for their migrations

Date: 2026-11-28

Task: K-252. Builds on decisions 0007 (deploy order: migrations, then the web app and the worker) and 0117 (the deploy plan).

## Context

The Arkansas bill runner (`ar-arkleg-bills`) logged 69 errors in run 5376 at 23:45 UTC on 2026-11-28, one per bill: `column s.entity does not exist`. The query is `_OPEN_SPONSORS` in `pipeline/legislators.py` (position 295 is its `s.entity`), on `core.bill_sponsors`, and `schema.sql` has that column: K-225 (#328) added it in migration `k225_legislator_links`. The SQL was right. The order was wrong:

- 23:33 UTC: #328 merged.
- 23:40 UTC: the archbox stand-in worker's `kc-update` timer fast-forwarded `~/kestrel-cron` to that commit. It follows `main` every 10 minutes and does not wait for the deploy workflow.
- 23:45 UTC: the Arkansas runner started on the new code and failed on every bill.
- 23:50 to 23:51 UTC: the deploy workflow applied `k225_legislator_links` to production.

The deploy workflow keeps the order (migrate, then check the worker out at the same commit), but any host that pulls `main` by itself can run code ahead of its schema. Tests cannot see this: they build their database from the same commit's migrations, so code and schema always match there. The failed bills stayed queued (`retry` in the runner's cursor), so the next daily run out of session reads them again; nothing was lost.

## Decision

1. `ingest.schema_revision()` (migration `k252_schema_revision`) returns the revisions in `public.alembic_version`. It is `security definer` because only the migration owner can read that table. It returns an empty array when the table does not exist.
2. `kestrel_ingest.schema_guard` reads the code's Alembic head from `packages/schema/alembic/versions` in the checkout and compares it with the database's revision. When the database's revision is an older revision of the code's history, it prints `schema guard: ...` and exits 75. A database at the head, or at a revision the checkout does not know (newer than the code, the normal state during a deploy), passes. With no versions directory or no database URL, it passes.
3. `infra/worker/run.sh` runs the guard before every worker command and exits 0 on 75, so a skipped start is not a failed one. Any other result from the guard (for example a database it cannot reach) lets the command run, so the guard never stops a job that would otherwise work. `KESTREL_SKIP_SCHEMA_GUARD=1` turns it off for one command.

## Consequence

- Between a migration's merge and its deploy, every worker job on a host that is ahead skips its start. On the archbox that is about 10 to 20 minutes per migration. If a deploy's migrate step fails, worker jobs stay skipped until it succeeds; the logs say why on every start.
- Each worker start opens one extra short connection (inside its kc-slot on the archbox) and one extra `uv run`.
- The guard also protects Kestrel-1 once it returns, and any later stand-in host. `kc-update` on the archbox needs no change.
