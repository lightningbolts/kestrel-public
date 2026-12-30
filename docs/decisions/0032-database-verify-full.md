# 0032 Production database connections check Supabase's certificate

- Date: 2026-11-21
- Task: none (production readiness)

## Context

Decision 0029 made every production connection use TLS with `sslmode=require`. That mode does
not check the server's certificate, so an active man in the middle could pose as the database
and collect role passwords. The Supabase session pooler's certificate chains to Supabase's own
root ("Supabase Root 2021 CA"), not a public one, so the system's trusted roots cannot check it.

## Decision

- `infra/certs/supabase-root-2021.crt` holds Supabase's root CA. The copy Supabase publishes and
  the root the pooler sends have the same SHA-256 fingerprint (in `infra/certs/README.md`), and
  `openssl s_client -verify_hostname` passes against it.
- Production URLs use `sslmode=verify-full&sslrootcert=<path to that file>`:
  - Worker server: `/srv/kestrel/infra/certs/supabase-root-2021.crt`, the deployed checkout. The
    scraper container mounts the same folder at the same path, so its URL works unchanged.
  - Deploy workflow: the migrate job raises `sslmode=require` in `PRODUCTION_DATABASE_URL` to
    `verify-full` with the checked-out file, and refuses a URL with no `sslmode`.
  - Hyperdrive: the CA is uploaded with `wrangler cert upload certificate-authority`, and both
    configurations use `--sslmode verify-full` with its id.
- pg8000 (ingest, ML, Alembic), node-postgres (Drizzle), and libpq (`pg_dump`, `psql`, the
  scraper's psycopg2) all read `sslrootcert`. Each was checked to accept the pooler with this
  file and reject it with only the system roots.

## Consequence

- A server without a certificate from Supabase's root, or with the wrong host name, is refused.
- When Supabase rotates its root (the current one expires 2031-04-26), replace the file, upload
  the new CA to Hyperdrive, and update the configs in the same change.
