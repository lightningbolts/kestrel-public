#!/usr/bin/env bash
# Runs packages/schema/tests/schema_test.sql as packages/schema/README.md requires: once as a
# superuser, and once after tests/owner_setup.sql (a superuser skips row-level security, so only
# the second run proves the policies work). Each mode runs on a database loaded from schema.sql
# and on one built from the migrations.
set -euo pipefail
root="$(cd "$(dirname "$0")/../.." && pwd)"
psql="$root/scripts/db/psql.sh"
. "$root/scripts/db/cluster-lock.sh"
schema="$root/packages/schema"

run_source() {
  local source="$1"
  local tmpl="${KESTREL_DB_NAME:-kestrel}_schema_tmpl_$source"
  "$psql" kestrel -c "drop database if exists $tmpl with (force)" -c "create database $tmpl"
  if [ "$source" = schema_sql ]; then
    "$psql" "$tmpl" -f - < "$schema/schema.sql" > /dev/null
  else
    "$root/scripts/db/migrate.sh" "$tmpl" > /dev/null
  fi
  for mode in superuser owner; do
    local db="${KESTREL_DB_NAME:-kestrel}_schema_test_${source}_${mode}"
    "$psql" kestrel \
      -c "drop database if exists $db with (force)" \
      -c "create database $db template $tmpl"
    if [ "$mode" = owner ] && [ -d "$schema/drizzle" ]; then "$psql" "$db" -f - < "$schema/tests/owner_setup.sql"; fi
    if [ -d "$schema/drizzle" ]; then
      "$psql" "$db" -f - < "$schema/tests/schema_test.sql"
    else
      "$psql" "$db" -f - < "$schema/tests/schema_core_test.sql"
    fi
    "$psql" kestrel -c "drop database $db with (force)"
    echo "schema tests passed ($source, $mode)"
  done
  "$psql" kestrel -c "drop database if exists $tmpl with (force)"
}

for source in schema_sql migrations; do
  run_source "$source"
done
