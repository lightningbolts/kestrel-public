#!/usr/bin/env bash
# Local only. Runs a Postgres client tool (pg_dump, pg_restore) inside the local database
# container, so the host needs no Postgres client. The connection comes from the PG* variables
# in the caller's environment (the backup job sets them from its database URL); stdin and stdout
# pass through. Usage: KESTREL_PG_DUMP="scripts/db/pg-tool.sh pg_dump" (see .env.example).
set -euo pipefail
exec docker compose -f "$(dirname "$0")/../../infra/docker-compose.dev.yml" exec -T \
  -e PGHOST -e PGPORT -e PGUSER -e PGPASSWORD -e PGDATABASE -e PGSSLMODE db "$@"
