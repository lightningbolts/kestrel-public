# 0022 Supabase check: roles, BYPASSRLS, and extensions

- Date: 2026-11-20
- Task: K-25

## Context

K-02 creates six login roles, gives `kestrel_ingest` and `kestrel_billing` BYPASSRLS, and installs extensions (`packages/schema/schema.sql`, section 0). On Supabase the `postgres` role is not a superuser, so TASKS.md asks for a check before K-02 merges.

## Check

The check ran on 2026-11-20 against the owner's new Supabase project for Kestrel (Postgres 17.12, us-east-2, Micro compute), connected as `postgres`.

- `postgres` is not a superuser. It has CREATEROLE and BYPASSRLS. On Postgres 16 and later, a CREATEROLE role may grant BYPASSRLS only when it holds BYPASSRLS itself, so this matters.
- `shared_preload_libraries` includes `pg_cron`.

Every step ran in one PL/pgSQL block that raised an exception at the end, so Postgres rolled the whole block back. A follow-up query confirmed that no `kestrel_*` role, no `partman` schema, and none of the extensions remained.

| Step | Result |
| --- | --- |
| `create extension` for citext, pg_trgm, btree_gist, postgis, vector | OK (1.6, 1.6, 1.7, 3.3.7, 0.8.2) |
| `create schema partman`, then `create extension pg_partman schema partman` | OK (5.3.1) |
| `create extension pg_cron` and `cron.schedule(...)` | OK (1.6.4) |
| `create role ... login` for scraper, ingest, normalizer, ml, web, billing | OK |
| `alter role kestrel_ingest bypassrls`, `alter role kestrel_billing bypassrls` | OK. Only these two roles had `rolbypassrls = t`. |

`pgcrypto` 1.3 is already installed on new Supabase projects.

## Decision

Supabase can host the K-02 schema as written. No change to the migrations is needed. Run them as `postgres`, the migration owner, through the deploy workflow (decision 0007). Supabase preloads `pg_cron`, so the partman maintenance job schedules itself in the database.

## Consequence

- K-02 can merge.
- Role passwords are still set by the host, never in the repo: `alter role ... password` in the Supabase SQL editor, with the values kept in the worker's `/etc/kestrel/worker.env` and the Worker secrets.
- The check ran on the project that may become production. Nothing in it persisted, but the first real migration still has to come from CI (AGENTS.md section 7).
