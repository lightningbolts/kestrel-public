#!/bin/sh
# The daily local cleanup that install-worktree-sweep.sh schedules (decisions 0488 and 0973).
# Each step runs even when the other fails: local Postgres is often stopped at 04:30.
uv=${1:-uv}
cd "$(dirname "$0")/../.." || exit 1
failed=0
"$uv" run --frozen python -m scripts.dev.prune_worktrees || failed=1
"$uv" run --frozen python -m scripts.testing.clean_test_dbs || failed=1
exit "$failed"
