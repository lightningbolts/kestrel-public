#!/usr/bin/env bash
# K-88: checks that Drizzle migration 0010 moves every app.watchlist_items.position value into
# app.positions as decision 0141 says (amend becomes support if amended). Builds a scratch
# database at Alembic head and Drizzle 0009, loads tests/positions_migration_before.sql, applies
# 0010, then runs tests/positions_migration_after.sql. Local only, like migrate.sh.
set -euo pipefail
root="$(cd "$(dirname "$0")/../.." && pwd)"
psql="$root/scripts/db/psql.sh"
. "$root/scripts/db/cluster-lock.sh"
schema="$root/packages/schema"
if [ ! -d "$schema/drizzle" ]; then
  echo "positions migration test skipped (open-core mode: no $schema/drizzle)"
  exit 0
fi
db="${KESTREL_DB_NAME:-kestrel}_positions_migration"
trap '"$psql" kestrel -c "drop database if exists $db with (force)" > /dev/null 2>&1 || true; rm -rf "${_lock:-}"' EXIT

"$psql" kestrel -c "drop database if exists $db with (force)" -c "create database $db" > /dev/null
(cd "$schema" && DATABASE_URL="postgres://kestrel:kestrel@${KESTREL_DB_HOST:-localhost}:5432/$db" \
  uv run --frozen alembic -c alembic.ini upgrade head > /dev/null)
# Drizzle's statement-breakpoint markers are SQL comments, so psql runs each file as it is.
for f in "$schema"/drizzle/000[0-9]_*.sql; do
  "$psql" "$db" -f - < "$f" > /dev/null
done
"$psql" "$db" -f - < "$schema/tests/positions_migration_before.sql"
"$psql" "$db" -f - < "$schema/drizzle/0010_graded_positions.sql" > /dev/null
"$psql" "$db" -f - < "$schema/tests/positions_migration_after.sql"
