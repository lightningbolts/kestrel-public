# Targets named in AGENTS.md section 4. Run from the repo root.
# Needs: Docker, Node 22 or later (CI uses 24), and uv. pnpm runs through npx at the version in
# package.json, so nothing is installed globally.

PNPM ?= $(shell command -v pnpm 2>/dev/null || echo npx --yes pnpm@9.15.0)
UV ?= uv
# The local database this checkout uses. All checkouts share one Postgres container, so each
# git worktree that runs migrations or tests sets its own name, for example KESTREL_DB_NAME=kestrel_k05.
KESTREL_DB_NAME ?= kestrel
export PNPM KESTREL_DB_NAME
# pytest-xdist workers for `make test` (decision 0501): one per core, at most 8. Each worker copies
# the database to its own and holds about two connections. CI sets it explicitly; PYTEST_WORKERS=0
# runs the tests in one process.
PYTEST_WORKERS ?= $(shell n=$$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo 1); echo $$(( n < 8 ? n : 8 )))

COMPOSE := docker compose -f infra/docker-compose.dev.yml

.PHONY: setup db-up db-down db-reset migrate check test test-python test-web journeys check-files check-licenses check-set-config check-no-mock check-css \
	check-migrations check-tasks check-decisions check-soft-nav check-first-load decision-number tasks public-routes schema-drift check-rls check-drizzle partman-maintenance \
	restore-test staging-up staging-down clean-test-dbs prune-worktrees install-worktree-sweep

setup:
	$(PNPM) install --frozen-lockfile
	$(UV) sync --frozen

# Starts the container, then brings $(KESTREL_DB_NAME) up to the latest migrations.
db-up:
	$(COMPOSE) up -d --build --wait
	scripts/db/migrate.sh

# The staging Postgres for the Open States dump (port 5433, database openstates). Local only;
# the full restore runs on the worker server (scripts/openstates/restore-dump.sh).
staging-up:
	$(COMPOSE) --profile staging up -d --wait staging

staging-down:
	$(COMPOSE) --profile staging stop staging

db-down:
	$(COMPOSE) down

# Deletes the local database volume. Local only.
db-reset:
	$(COMPOSE) down -v

# Alembic (core, ingest, ml, roles, grants), then Drizzle (app), on the local database.
migrate:
	scripts/db/migrate.sh

# Builds a database from the migrations and one from schema.sql, and fails on any difference.
schema-drift:
	scripts/db/schema-drift.sh
	scripts/db/positions-migration-test.sh

# Fails when an app table in the migrated local database has no row-level security policy.
check-rls:
	$(UV) run python scripts/checks/rls.py

# Fails when the Drizzle models, the latest drizzle-kit snapshot, and the migrated local database
# disagree, so the next generated migration is right (docs/decisions/0006).
check-drizzle:
	$(UV) run python scripts/checks/drizzle_snapshot.py

# The daily partition maintenance (the worker's cron job), against the local database.
partman-maintenance:
	DATABASE_URL=postgres://kestrel:kestrel@localhost:5432/$(KESTREL_DB_NAME) $(UV) run python -m kestrel_ingest.maintenance

# K-14: the nightly app dump, through a fake R2, restored to a scratch database, passes the
# row-level security tests (docs/decisions/0011). Never calls real R2.
restore-test:
	scripts/db/restore-test.sh

check: check-files check-set-config check-licenses check-no-mock check-soft-nav check-css check-migrations check-tasks check-decisions check-first-load
	$(UV) run ruff check .
	$(UV) run ruff format --check .
	$(UV) run mypy
	$(PNPM) -r lint
	$(PNPM) -r typecheck

check-files:
	$(UV) run python scripts/checks/file_size.py $(if $(RANGE),--range $(RANGE))

check-set-config:
	$(UV) run python scripts/checks/set_config.py

check-no-mock:
	$(UV) run python scripts/checks/no_mock.py

# Reads the live law pages, so it runs by hand, never in CI (K-1070, decision 0934).
check-topic-readings:
	$(UV) run python scripts/checks/topic_readings.py

# Fails on a page load where the web app should navigate in place (K-645, decision 0657).
check-soft-nav:
	$(UV) run python scripts/checks/soft_nav.py

# Fails on a stylesheet whose braces do not balance or whose rules nest by accident (K-39).
check-css:
	$(UV) run python scripts/checks/css_braces.py

# Fails when a route's first-load chunks include QuickJS (K-742, decision 0713).
check-first-load:
	node apps/web/scripts/check-first-load-js.mjs

# Fails unless the Alembic revisions have unique ids and one head (decision 0153), or when the Drizzle
# journal orders a migration so the migrator would skip it (decision 0711).
check-migrations:
	$(UV) run python scripts/checks/migrations.py
	$(UV) run python scripts/checks/drizzle_journal.py

# Fails on two decision files with one number (decision 0156). `make decision-number` prints the next.
check-decisions:
	$(UV) run python scripts/checks/decisions.py

decision-number:
	@$(UV) run python scripts/checks/decisions.py --next

# Fails on a task file in docs/tasks/ that is malformed or repeats a task (decision 0153).
check-tasks:
	$(UV) run python scripts/checks/tasks.py

# Prints every task in build order: docs/TASKS.md, then docs/tasks/ (decision 0153).
tasks:
	@$(UV) run python scripts/checks/tasks.py --list

check-licenses:
	$(UV) run python scripts/checks/licenses.py

public-routes:
	$(UV) run python scripts/checks/public_routes.py $(if $(SUMMARY),--summary $(SUMMARY))

# Both parts, one after the other. `make -j2 test` runs them side by side, as CI does; the web tests
# then need a database of their own, a copy named by WEB_DB_NAME (decision 0922).
test: test-python test-web

test-python:
	scripts/db/schema-test.sh
	scripts/db/schema-drift.sh
	scripts/db/positions-migration-test.sh
	$(UV) run python scripts/checks/rls.py
	$(UV) run python scripts/checks/drizzle_snapshot.py
	scripts/db/restore-test.sh
	$(UV) run pytest -n $(PYTEST_WORKERS) --dist worksteal

WEB_DB_NAME ?= $(KESTREL_DB_NAME)
test-web:
	KESTREL_DB_NAME=$(WEB_DB_NAME) $(PNPM) -r test
	E2E_REUSE_BUILD=1 KESTREL_DB_NAME=$(WEB_DB_NAME) $(PNPM) --filter @kestrel/e2e journeys

# The main user journeys alone, in Playwright (K-1140, decision 0952). Builds the web app first;
# E2E_REUSE_BUILD=1 serves the build already in apps/web/.next, for a run that changed only journeys.
journeys:
	KESTREL_DB_NAME=$(WEB_DB_NAME) $(PNPM) --filter @kestrel/e2e journeys

# Drops the scratch databases test runs left behind: those of killed runs, and any database named
# like a scratch copy (<base>_t1a2b3c4d and so on) that nobody is connected to. Never a template or
# a named database such as kestrel or kestrel_k175. DRY_RUN=1 lists them instead (decision 0271).
clean-test-dbs:
	$(UV) run python -m scripts.testing.clean_test_dbs $(if $(DRY_RUN),--dry-run)

# Removes git worktrees whose work is on GitHub (on a remote branch, or the last commit of a merged
# PR) when they are clean, unlocked, not open in any process, and unchanged for 6 hours. Branches
# stay. DRY_RUN=1 lists them instead (decision 0488).
prune-worktrees:
	$(UV) run python -m scripts.dev.prune_worktrees $(if $(DRY_RUN),--dry-run)

# Runs prune-worktrees and clean-test-dbs from this checkout every day at 04:30 (macOS launchd). Run it again after
# moving the checkout. UNINSTALL=1 removes the job.
install-worktree-sweep:
	scripts/dev/install-worktree-sweep.sh $(if $(UNINSTALL),--uninstall)
