#!/usr/bin/env bash
# Builds one fresh database from packages/schema/schema.sql and one from the migrations, then
# compares their schema dumps (tables, columns, keys, indexes, functions, policies, grants, and
# default privileges) and their pg_partman settings. Any difference fails (AGENTS.md rule 23).
# The migration tools' own bookkeeping (public.alembic_version, the drizzle schema) is left out.
set -euo pipefail
root="$(cd "$(dirname "$0")/../.." && pwd)"
psql="$root/scripts/db/psql.sh"
. "$root/scripts/db/cluster-lock.sh"
compose=(docker compose -f "$root/infra/docker-compose.dev.yml" exec -T db)
prefix="${KESTREL_DB_NAME:-kestrel}"
from_sql="${prefix}_drift_schema_sql"
from_migrations="${prefix}_drift_migrations"
out="$(mktemp -d)"
trap 'rm -rf "$out" "${_lock:-}"' EXIT

for db in "$from_sql" "$from_migrations"; do
  "$psql" kestrel -c "drop database if exists $db with (force)" -c "create database $db"
done
"$psql" "$from_sql" -f - < "$root/packages/schema/schema.sql"
"$root/scripts/db/migrate.sh" "$from_migrations" > /dev/null

extra_excludes=()
if [ ! -d "$root/packages/schema/drizzle" ]; then
  extra_excludes+=(--exclude-schema=app)
fi
snapshot() {
  "${compose[@]}" pg_dump -U kestrel -d "$1" --schema-only \
      --exclude-schema=drizzle --exclude-table=public.alembic_version "${extra_excludes[@]}" \
    | grep -v -E '^\\(un)?restrict ' # pg_dump adds a random key on these lines
  echo "-- pg_partman settings"
  "$psql" "$1" -At -c "select parent_table, control, partition_interval, premake, automatic_maintenance
                       from partman.part_config order by parent_table"
}
snapshot "$from_sql" > "$out/schema_sql.dump"
snapshot "$from_migrations" > "$out/migrations.dump"

status=0
if ! diff -u --label schema.sql --label migrations "$out/schema_sql.dump" "$out/migrations.dump"; then
  echo "FAIL: the migrations do not build the database that schema.sql describes" >&2
  status=1
fi
for db in "$from_sql" "$from_migrations"; do "$psql" kestrel -c "drop database $db with (force)"; done
[ "$status" = 0 ] && echo "schema drift check passed: migrations match schema.sql"
exit "$status"
