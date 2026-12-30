#!/usr/bin/env bash
# Run psql inside the local database container, so the host needs no Postgres client.
# Usage: scripts/db/psql.sh <database> [psql args...]   (SQL on stdin with -f -)
set -euo pipefail
db="$1"; shift
exec docker compose -f "$(dirname "$0")/../../infra/docker-compose.dev.yml" exec -T db \
  psql -U kestrel -d "$db" -v ON_ERROR_STOP=1 -q "$@"
