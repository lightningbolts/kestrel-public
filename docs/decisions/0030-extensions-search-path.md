# 0030 pgcrypto on Supabase: ids without it, and extensions on each role's search path

## Context

Supabase installs pgcrypto in the `extensions` schema before our baseline runs, so the
baseline's `create extension if not exists pgcrypto` does nothing there. Only the `postgres`
role has `extensions` on its search path. Every Kestrel login role has the default
`"$user", public`.

The first production cron runs showed what that breaks. `public.uuid_v7()` is the default for
almost every primary key, and it called pgcrypto's `gen_random_bytes` without a schema. So any
insert by the worker roles failed with `function gen_random_bytes(integer) does not exist`. The
same lookup affects `pgp_sym_encrypt` and `pgp_sym_decrypt` (Slack webhooks, run by kestrel_web
and kestrel_ingest), and `digest()` in the invitation functions, whose own search path is
`app, public, pg_temp`. Locally and in CI, pgcrypto is in `public`, so the tests never saw any of
this.

## Decision

- `uuid_v7()` takes its 16 random bytes from `uuid_send(gen_random_uuid())`. That function is
  built in since Postgres 13 and is always in `pg_catalog`, so ids need no extension at all.
- Alembic revision 0003 sets each login role's search path to `"$user", public, extensions`, the
  same as `postgres` on Supabase. Postgres skips a schema on the path that does not exist, so
  local databases behave as before. schema.sql says the same.
- The same revision grants each login role usage on `extensions`, where that schema exists. A
  role skips a schema on its path that it cannot use, and Supabase grants it only to its own roles.
- Schema test 13c calls `uuid_v7()` with only `pg_catalog` on the path.
- Role settings cannot reach the `security definer` functions that set their own search path
  (`app.accept_invitation`, `app.invitation_preview`). They are app schema, so Drizzle owns them
  (rule 23). They are fixed in a separate Drizzle migration on k-integration, which already holds
  Drizzle 0005, to keep the two branches' migration numbers from clashing.

## Consequence

- Worker inserts, Slack encryption, and ids work on Supabase. Nothing changes locally.
- A new function that calls an extension must either be safe with only `pg_catalog` on the path,
  or include `extensions` in its own `set search_path`.
- Role settings live on the cluster, not in a dump, so the schema drift check cannot see them.
  The migration and schema.sql carry the same lines.
