#!/usr/bin/env bash
# Restores the Open States PostgreSQL dump into the staging database, as the `os` schema
# (spec sections 2 and 5, TASKS.md K-03). Run it on the worker server. The full dump is about
# 11 GB, and the restored tables need several times that, so it does not fit on a laptop.
#
#   scripts/openstates/restore-dump.sh [--month YYYY-MM] [--file PATH] [--schema-file PATH]
#                                      [--skip-r2]
#
# Steps:
#   1. Downloads https://data.openstates.org/postgres/monthly/<YYYY-MM>-public.pgdump and its
#      schema, https://data.openstates.org/postgres/schema/<YYYY-MM>-schema.pgdump, into
#      $OPENSTATES_DUMP_DIR, unless --file and --schema-file name dumps already on disk. The
#      monthly dump holds only table data; the tables, keys, and indexes are in the schema dump.
#      A --file dump that has its own table definitions needs no schema dump.
#   2. Uploads both to R2 under openstates/postgres/ (AGENTS.md rule 3: the raw payload is
#      stored before anything parses it). --skip-r2 is for local tests only.
#   3. Restores only the opencivicdata_* tables, their data, primary keys, and indexes. Foreign
#      keys are left out: staging is a read-only copy, and some point at tables not restored.
#   4. Moves those tables from public to os, grants kestrel_normalizer read access, analyzes.
#   5. Writes <dump>.manifest.json (URL, SHA-256, bytes, R2 key, fetch time) for
#      `python -m kestrel_ingest.openstates.backfill --manifest`.
#
# Needs: curl, pg_restore and psql (client 17 or later), sha256sum or shasum, and the aws CLI
# for the R2 upload (multipart: the dump is over R2's 5 GB single-upload limit). Without `aws` on
# the PATH it runs the CLI through `uv tool run --from awscli aws` (the worker has uv, not uvx).
# Environment: STAGING_DATABASE_URL; for the download KESTREL_BOT_DOMAIN and
# SCRAPER_CONTACT_EMAIL (rule 13 User-Agent); for R2 R2_ACCOUNT_ID, R2_ACCESS_KEY_ID,
# R2_SECRET_ACCESS_KEY, R2_BUCKET. Never point STAGING_DATABASE_URL at production.
set -euo pipefail

month="$(date -u +%Y-%m)"
file=""
schema_file=""
skip_r2=0
while [ $# -gt 0 ]; do
  case "$1" in
    --month) month="$2"; shift 2 ;;
    --file) file="$2"; shift 2 ;;
    --schema-file) schema_file="$2"; shift 2 ;;
    --skip-r2) skip_r2=1; shift ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done
: "${STAGING_DATABASE_URL:?set STAGING_DATABASE_URL (see .env.example)}"
name="${month}-public.pgdump"
url="https://data.openstates.org/postgres/monthly/${name}"

dir="${OPENSTATES_DUMP_DIR:-/var/lib/kestrel/openstates}"
ua=""
download() {  # url path
  if [ -z "$ua" ]; then
    : "${KESTREL_BOT_DOMAIN:?set KESTREL_BOT_DOMAIN for the User-Agent (AGENTS.md rule 13)}"
    : "${SCRAPER_CONTACT_EMAIL:?set SCRAPER_CONTACT_EMAIL for the User-Agent (AGENTS.md rule 13)}"
    version="$(git -C "$(dirname "$0")" rev-parse --short HEAD 2>/dev/null || echo 0)"
    ua="Kestrel/${version} (+https://${KESTREL_BOT_DOMAIN}/bot; ${SCRAPER_CONTACT_EMAIL})"
  fi
  mkdir -p "$(dirname "$2")"
  echo "downloading $1 to $2"
  curl -fL --retry 5 -C - -o "$2" -A "$ua" "$1"
}
if [ -z "$file" ]; then
  file="$dir/$name"
  download "$url" "$file"
else
  name="$(basename "$file")"
  url="https://data.openstates.org/postgres/monthly/${name}"
  month="${name%-public.pgdump}"
fi
# The monthly dump has no table definitions; they come from the schema dump of the same month.
if pg_restore -l "$file" | grep -E '^[0-9]+; [0-9]+ [0-9]+ TABLE public opencivicdata_' > /dev/null; then
  ddl="$file"
else
  if [ -z "$schema_file" ]; then
    schema_file="$(dirname "$file")/${month}-schema.pgdump"
    [ -s "$schema_file" ] || download \
      "https://data.openstates.org/postgres/schema/${month}-schema.pgdump" "$schema_file"
  fi
  ddl="$schema_file"
fi
fetched_at="$(date -u -r "$file" +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || date -u +%Y-%m-%dT%H:%M:%SZ)"

if command -v sha256sum > /dev/null; then sha="$(sha256sum "$file" | cut -d' ' -f1)"
else sha="$(shasum -a 256 "$file" | cut -d' ' -f1)"; fi
bytes="$(wc -c < "$file" | tr -d ' ')"
key="openstates/postgres/${name}"

if [ "$skip_r2" = 0 ]; then
  : "${R2_ACCOUNT_ID:?set R2_ACCOUNT_ID, or pass --skip-r2 for a local test}"
  endpoint="https://${R2_ACCOUNT_ID}.r2.cloudflarestorage.com"
  export AWS_ACCESS_KEY_ID="${R2_ACCESS_KEY_ID:?}" AWS_SECRET_ACCESS_KEY="${R2_SECRET_ACCESS_KEY:?}"
  export AWS_DEFAULT_REGION=auto
  if command -v aws > /dev/null; then aws=(aws); else aws=(uv tool run --from awscli aws); fi
  upload() {  # path key
    local size stored
    size="$(wc -c < "$1" | tr -d ' ')"
    stored="$("${aws[@]}" s3api head-object --endpoint-url "$endpoint" --bucket "${R2_BUCKET:?}" \
      --key "$2" --query ContentLength --output text 2>/dev/null || echo none)"
    if [ "$stored" = "$size" ]; then
      echo "R2 already has $2 ($size bytes)"
    else
      echo "uploading $2 to R2"
      "${aws[@]}" s3 cp --endpoint-url "$endpoint" --only-show-errors "$1" "s3://${R2_BUCKET}/$2"
    fi
  }
  upload "$file" "$key"
  [ "$ddl" = "$file" ] || upload "$ddl" "openstates/postgres/$(basename "$ddl")"
else
  echo "warning: --skip-r2: the dump is not in R2, so this restore is for local tests only" >&2
fi

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
pg_restore -l "$ddl" \
  | grep -E '^[0-9]+; [0-9]+ [0-9]+ (TABLE|SEQUENCE|SEQUENCE OWNED BY|DEFAULT) public opencivicdata_' \
  > "$work/tables.list"
pg_restore -l "$file" | grep -E '^[0-9]+; [0-9]+ [0-9]+ TABLE DATA public opencivicdata_' \
  > "$work/data.list"
pg_restore -l "$ddl" | grep -E '^[0-9]+; [0-9]+ [0-9]+ (INDEX|CONSTRAINT) public opencivicdata_' \
  > "$work/keys.list"
# Open States uses PostGIS types; create the extensions the schema dump lists.
for ext in $(pg_restore -l "$ddl" | sed -nE 's/^[0-9]+; [0-9]+ [0-9]+ EXTENSION - ([a-z_]+).*/\1/p'); do
  psql "$STAGING_DATABASE_URL" -v ON_ERROR_STOP=1 -q -c "create extension if not exists \"$ext\""
done
echo "restoring $(wc -l < "$work/tables.list" | tr -d ' ') opencivicdata tables" \
  "($(wc -l < "$work/data.list" | tr -d ' ') with data)"

psql "$STAGING_DATABASE_URL" -v ON_ERROR_STOP=1 -q <<'SQL'
drop schema if exists os cascade;
do $$
declare t text;
begin
  for t in select tablename from pg_tables where schemaname = 'public' and tablename like 'opencivicdata\_%' loop
    execute format('drop table public.%I cascade', t);
  end loop;
  for t in select sequencename from pg_sequences where schemaname = 'public' and sequencename like 'opencivicdata\_%' loop
    execute format('drop sequence public.%I', t);
  end loop;
end $$;
SQL
restore() {  # list dump [jobs]
  pg_restore --no-owner --no-privileges --exit-on-error --jobs "${3:-1}" -L "$1" \
    -d "$STAGING_DATABASE_URL" "$2"
}
restore "$work/tables.list" "$ddl"
restore "$work/data.list" "$file" "${RESTORE_JOBS:-4}"
restore "$work/keys.list" "$ddl" "${RESTORE_JOBS:-4}"

psql "$STAGING_DATABASE_URL" -v ON_ERROR_STOP=1 -q <<'SQL'
begin;
create schema os;
do $$
declare t text;
begin
  for t in select tablename from pg_tables where schemaname = 'public' and tablename like 'opencivicdata\_%' loop
    execute format('alter table public.%I set schema os', t);
  end loop;
  if exists (select from pg_roles where rolname = 'kestrel_normalizer') then
    grant usage on schema os to kestrel_normalizer;
    grant select on all tables in schema os to kestrel_normalizer;
  end if;
end $$;
commit;
analyze;
SQL

manifest="${file}.manifest.json"
cat > "$manifest" <<JSON
{
  "url": "$url",
  "sha256": "$sha",
  "bytes": $bytes,
  "object_key": "$key",
  "fetched_at": "$fetched_at"
}
JSON
echo "restored $name into os; manifest at $manifest"
