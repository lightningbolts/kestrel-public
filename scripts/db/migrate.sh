#!/usr/bin/env bash
# Local only. Applies the Alembic migrations (core, ingest, ml, roles, grants), then the Drizzle
# migrations (app), to a local database, then gives the six login roles their local passwords.
# Usage: scripts/db/migrate.sh [database]   (default: $KESTREL_DB_NAME, else kestrel)
# Creates the database if it does not exist. Safe to run again: applied migrations are skipped.
# Never point this at a shared or production database (AGENTS.md section 7, Safety). Production
# migrations run in CI with the host's own DATABASE_URL.
set -euo pipefail
root="$(cd "$(dirname "$0")/../.." && pwd)"
psql="$root/scripts/db/psql.sh"
. "$root/scripts/db/cluster-lock.sh"
db="${1:-${KESTREL_DB_NAME:-kestrel}}"
if [ "$("$psql" kestrel -At -c "select count(*) from pg_database where datname = '$db'")" = 0 ]; then
  "$psql" kestrel -c "create database $db"
fi
export DATABASE_URL="postgres://kestrel:kestrel@${KESTREL_DB_HOST:-localhost}:5432/$db"

# A database loaded from schema.sql by K-01 has the tables but no Alembic history.
legacy="$("$psql" "$db" -At -c "select to_regclass('core.bills') is not null and to_regclass('public.alembic_version') is null")"
if [ "$legacy" = "t" ]; then
  echo "The $db database was loaded from schema.sql, not migrations. Run make db-reset db-up migrate." >&2
  exit 1
fi

(cd "$root/packages/schema" && uv run --frozen alembic -c alembic.ini upgrade head)
if [ -d "$root/packages/schema/drizzle" ]; then
  ${PNPM:-npx --yes pnpm@9.15.0} --dir "$root" --filter @kestrel/schema --silent migrate
else
  echo "skipping Drizzle migrations (open-core mode: no packages/schema/drizzle)"
fi

# The migrations create the roles without passwords ("Passwords are set by the host").
# The local host sets each one to the role name. docs/decisions/0001-k01-local-database.md
for role in kestrel_scraper kestrel_ingest kestrel_normalizer kestrel_ml kestrel_web kestrel_billing; do
  "$psql" "$db" -c "alter role $role password '$role'"
done
echo "migrations applied to $db; local role passwords set"
