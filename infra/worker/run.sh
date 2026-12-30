#!/usr/bin/env bash
# Runs one worker command with the host's secrets, for cron entries on the worker server:
#   infra/worker/run.sh python -m kestrel_ingest.maintenance
# Secrets live in /etc/kestrel/worker.env (KEY=value lines, readable only by the deploy user),
# never in the repo (AGENTS.md rule 21). Override the path with KESTREL_ENV_FILE.
set -euo pipefail
root="$(cd "$(dirname "$0")/../.." && pwd)"
# Only one host runs the jobs (K-315, decision 0388): on a host with
# /etc/kestrel/worker.disabled (KESTREL_WORKER_DISABLED_FILE), a job logs that and exits 0
# before it reads a secret or connects.
disabled="${KESTREL_WORKER_DISABLED_FILE:-/etc/kestrel/worker.disabled}"
if [ -e "$disabled" ]; then
  echo "$(date -u +%FT%TZ) worker disabled on this host ($disabled), skipped"
  exit 0
fi
# No stale code after boot (K-439, decision 0497): the crontab's @reboot line creates this
# marker and runs infra/worker/update.sh --boot, which removes it when it finishes. Until then,
# or for KESTREL_BOOT_WAIT seconds (15 minutes) at most, a job logs that and exits 0.
boot_marker="${KESTREL_BOOT_MARKER:-/var/lib/kestrel/boot-pending}"
if [ -e "$boot_marker" ]; then
  printf -v now '%(%s)T' -1
  marked="$(stat -c %Y "$boot_marker" 2> /dev/null || echo 0)"
  if [ $((now - marked)) -lt "${KESTREL_BOOT_WAIT:-900}" ]; then
    echo "$(date -u +%FT%TZ) waiting for the boot update ($boot_marker), skipped"
    exit 0
  fi
fi
env_file="${KESTREL_ENV_FILE:-/etc/kestrel/worker.env}"
if [ -r "$env_file" ]; then
  set -a
  # shellcheck disable=SC1090
  . "$env_file"
  set +a
fi
# Every fetch shares its per-host spacing through the database, so the worker server and the
# archbox together keep one request per second per host (decision 0079).
export KESTREL_SHARED_PACING="${KESTREL_SHARED_PACING:-1}"
# Jobs reach the Supabase pooler in transaction mode, so an idle connection holds no server
# connection (decisions 0340 and 0365). A module that keeps session state asks for the session
# pooler itself (`db.connect(session=True)`).
export KESTREL_POOL_MODE="${KESTREL_POOL_MODE:-transaction}"
# Per-host pacing files, the robots.txt copies (24 hours at most, RFC 9309) and the schema
# guard's records (decision 0365).
export KESTREL_RATE_DIR="${KESTREL_RATE_DIR:-/tmp/kestrel-rate}"
cd "$root"

# The checkout's commit, read from .git with shell builtins only, so no start runs
# `git rev-parse` (decision 0365). Sets `commit`, or leaves it empty.
commit=""
read_head() {
  local dir="$root/.git" line="" ref common sha name
  if [ -f "$dir" ]; then # a worktree: ".git" names its git directory
    read -r line <"$dir" || [ -n "$line" ] || return 0
    dir="${line#gitdir: }"
    case "$dir" in /*) ;; *) dir="$root/$dir" ;; esac
  fi
  [ -r "$dir/HEAD" ] || return 0
  line=""
  read -r line <"$dir/HEAD" || [ -n "$line" ] || return 0
  case "$line" in
    "ref: "*) ref="${line#ref: }" ;;
    *) commit="$line"; return 0 ;;
  esac
  common="$dir"
  if [ -r "$dir/commondir" ]; then
    line=""
    read -r line <"$dir/commondir" || [ -n "$line" ] || return 0
    case "$line" in /*) common="$line" ;; *) common="$dir/$line" ;; esac
  fi
  if [ -r "$common/$ref" ]; then
    line=""
    read -r line <"$common/$ref" || [ -n "$line" ] || return 0
    commit="$line"
    return 0
  fi
  [ -r "$common/packed-refs" ] || return 0
  while read -r sha name; do
    if [ "$name" = "$ref" ]; then
      commit="$sha"
      return 0
    fi
  done <"$common/packed-refs"
}
if [ -z "${KESTREL_CODE_VERSION:-}" ]; then
  read_head
  if [[ "$commit" =~ ^[0-9a-f]{40}$ ]]; then
    export KESTREL_CODE_VERSION="$commit"
  fi
fi

# Skip the job while the database is behind this checkout's migrations, so code never runs
# against columns its deploy has not added yet (K-252, decision 0328). Exit 75 means "not now";
# anything else from the guard (a database it cannot reach) lets the job run and fail as it would.
# A database that has reached a commit's migrations stays there, so the guard runs once per
# database, commit and migration count, and writes a record that later starts check instead of
# starting a second Python process (decision 0365).
if [ -z "${KESTREL_SKIP_SCHEMA_GUARD:-}" ]; then
  sentinel=""
  db_url="${KESTREL_NORMALIZER_DATABASE_URL:-${DATABASE_URL:-}}"
  if [ -n "$db_url" ] && [[ "${KESTREL_CODE_VERSION:-}" =~ ^[0-9a-f]{40}$ ]]; then
    versions=("$root"/packages/schema/alembic/versions/*.py)
    db_hash="$(printf '%s' "$db_url" | sha256sum)"
    sentinel="$KESTREL_RATE_DIR/schema-guard/${db_hash:0:16}-$KESTREL_CODE_VERSION-${#versions[@]}"
  fi
  if [ -z "$sentinel" ] || [ ! -e "$sentinel" ]; then
    guard=0
    if [ -n "$sentinel" ]; then
      uv run --frozen --no-dev python -m kestrel_ingest.schema_guard --sentinel "$sentinel" || guard=$?
    else
      uv run --frozen --no-dev python -m kestrel_ingest.schema_guard || guard=$?
    fi
    if [ "$guard" -eq 75 ]; then
      exit 0
    fi
  fi
fi
exec uv run --frozen --no-dev "$@"
