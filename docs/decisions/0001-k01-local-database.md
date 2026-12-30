# 0001 Repo foundation choices for K-01

- Date: 2026-11-19
- Task: K-01

## Context

K-01 sets up the local database, CI, and the three repo checks. The spec and TASKS.md leave
several points open, and the owner approved the recommendations below before the work began.

1. TASKS.md and AGENTS.md cite technical spec section 19, but the spec in `docs/spec/` ends at
   section 17.
2. `make migrate` should apply Alembic and Drizzle migrations, but those arrive in K-02. K-01
   loads `packages/schema/schema.sql` instead.
3. `schema.sql` creates six login roles without passwords ("Passwords are set by the host").
   The local host has to set them.
4. Rule 17 requires a session on every route, but sign-in and the `public()` wrapper arrive in
   K-09, and K-01 adds a health page.
5. "1 MB" and "GPL package" need exact definitions for a machine check.
6. TASKS.md asks for an image on top of the official PostGIS 17 image.

## Decision

1. Until a spec with section 19 exists, AGENTS.md section 6 stands in for "the tests in
   section 19".
2. `make migrate` runs `scripts/db/migrate.sh`, which loads `schema.sql` once (it skips the
   load when `core.bills` exists) and then sets local passwords. K-02 replaces the load with
   migrations.
3. Locally, each of the six roles has its own name as its password (for example `kestrel_web`
   / `kestrel_web`). Only `scripts/db/migrate.sh` sets these, and only against the local
   Docker database. Shared and production hosts set real passwords in their secret stores.
4. `/health` is public. It shows run times, targets, and counts, never error text. It opts out
   through a minimal marker, `route.public(...)` in `apps/web/lib/route.ts`. The name `public`
   is a reserved word in JavaScript, so it is exported under that name and called through the
   module namespace. K-09 adds the session check and the rate limit to the same module. CI
   lists every public route in the job summary (`scripts/checks/public_routes.py`).
5. 1 MB means 1,000,000 bytes. On a pull request the check also reads every blob the commits
   add, so a large file added and then deleted still fails. The license scan fails on GPL,
   AGPL, and LGPL, and on any lockfile it cannot read, outside `infra/openstates/`. An SPDX
   `OR` expression passes when one choice is not copyleft. Exceptions go in
   `scripts/checks/license-allowlist.txt` with a reason and the owner's approval.
6. The image builds on `postgis/postgis:17-3.6`. The `17-3.5` image is built on Debian
   bullseye, which the Postgres apt repository no longer serves, so the build fails on it.
   pgvector 0.8.7 and pg_partman 5.5.1 are built from tagged source. The PostGIS image is
   published for linux/amd64 only, so Apple silicon runs it under emulation.

Two dependency choices follow from point 5:

- The Python tests use `pg8000` (BSD-3-Clause) instead of `psycopg`, which is LGPL-3.0.
- The web app removes `sharp` with a pnpm override. Next.js pulls it in for image
  optimization, and its `@img/sharp-libvips` binaries are LGPL-3.0. On Workers, images go
  through Cloudflare, so the app never uses `sharp`.

## Consequence

- A new copyleft dependency fails CI until the owner approves an allowlist entry.
- The ingestion services need a Postgres driver in K-03 or K-05. `pg8000` or `asyncpg`
  (Apache-2.0) passes the scan; `psycopg` needs an allowlist entry.
- `next/image` optimization does not work under `next start`. Use Cloudflare Images.
- When the spec gains section 19, re-check point 1, and update `make test` if section 19 adds
  tests.
