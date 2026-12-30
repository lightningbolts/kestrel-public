#!/usr/bin/env bash
# CI only: applies the Alembic migrations (core, ingest, ml, roles, grants), then the Drizzle
# migrations (app), to the production database. Called by .github/workflows/deploy.yml.
# AGENTS.md section 7: never run a migration against production from a laptop. The guard below
# refuses to run outside GitHub Actions. Unlike scripts/db/migrate.sh, this script creates no
# database and sets no role passwords: the host sets those (docs/decisions/0007-k26-ci-cd.md).
set -euo pipefail
if [ "${GITHUB_ACTIONS:-}" != "true" ] || [ "${KESTREL_ENV:-}" != "production" ]; then
  echo "migrate-production.sh runs only in the deploy workflow. Use make migrate locally." >&2
  exit 1
fi
: "${DATABASE_URL:?DATABASE_URL must be the production migration owner URL}"
root="$(cd "$(dirname "$0")/../.." && pwd)"
(cd "$root/packages/schema" && uv run --frozen alembic -c alembic.ini upgrade head)
${PNPM:-npx --yes pnpm@9.15.0} --dir "$root" --filter @kestrel/schema --silent migrate
echo "production migrations applied"
