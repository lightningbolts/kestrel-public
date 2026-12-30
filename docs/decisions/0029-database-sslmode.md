# 0029 Database URLs carry sslmode, and every client honors it

- Date: 2026-11-21
- Task: none (found by the first production deploy)

## Context

The first run of the deploy workflow against the Supabase project failed in the migrate job. `PRODUCTION_DATABASE_URL` ends in `?sslmode=require`, and SQLAlchemy passed `sslmode` to pg8000, which has no such argument (`TypeError: connect() got an unexpected keyword argument 'sslmode'`).

The Python connection helpers had a second gap. They built pg8000 arguments from the URL's host, port, user, and password, and dropped the query string. So against Supabase they would have connected without TLS, sending role passwords in plain text, as Supabase does not force TLS by default.

The worker server and GitHub runners reach Supabase through the session pooler, because the direct connection is IPv6 only. The pooler's certificate comes from Supabase's own CA, not a public one.

## Decision

A database URL states its TLS mode with libpq's `sslmode`, and every client reads it the way libpq does:

| `sslmode` | pg8000 (`kestrel_ingest.db`, `kestrel_ml.db`, Alembic) |
| --- | --- |
| absent | pg8000's default: TLS if the server offers it, else plain text. For the local database only |
| `disable` | never TLS (`ssl_context=False`; pg8000 reads `None` as "try TLS first") |
| `require` | TLS, certificate not checked. With `sslrootcert`, the certificate is checked against that CA, as in libpq |
| `verify-ca` | TLS, certificate checked against `sslrootcert`, or the system roots |
| `verify-full` | as `verify-ca`, and the host name is checked too |
| `allow`, `prefer`, other | refused, because pg8000 cannot fall back between TLS and plain text |

- `kestrel_ingest.db.connect_kwargs` is the one place the ingest service turns a URL into pg8000 arguments. The backfill helper and the replay script use it.
- `kestrel_ml.db` repeats the same rules, because the ML service does not depend on ingest.
- Alembic's `env.py` removes `sslmode` from the URL and passes the matching `ssl_context` to pg8000.
- `drizzle.config.ts` adds `uselibpqcompat=true` when `sslmode=require`. Without it, node-postgres reads `require` as `verify-full` and would refuse the pooler's certificate. It adds nothing for `verify-ca` or `verify-full`: node-postgres's own reading of those checks against the system roots, and in libpq mode `verify-ca` would demand `sslrootcert`.
- The backup job already passes `sslmode` and `sslrootcert` to `pg_dump` as `PGSSLMODE` and `PGSSLROOTCERT`.

Production URLs use `sslmode=require`: Supabase session pooler, port 5432.

## Consequence

- Every production connection is encrypted. `require` does not check the certificate, so it guards against passive capture, not an active man in the middle. To check it, save Supabase's root certificate where each client can read it (the worker server, and the deploy workflow for migrations), then change the URLs to `sslmode=verify-full&sslrootcert=<path>`. Every client here supports that URL, but the switch is not made yet.
- A URL with `sslmode=prefer` now fails at connect time with a clear message, instead of silently going plain text.
- Local URLs carry no `sslmode`, and nothing changes for them.
