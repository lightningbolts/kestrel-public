#!/usr/bin/env bash
# Keeps the worker server on the newest deployable main by itself (K-439, decision 0497).
# Cron runs it every 10 minutes and at boot (infra/cron/crontab):
#
#   infra/worker/update.sh          # skip when another deploy holds the lock
#   infra/worker/update.sh --boot   # wait for the lock, then clear the boot marker
#
# It fetches origin/main, asks kestrel_ingest.deploy_target for the newest first-parent commit
# whose migrations production has applied, and when that differs from HEAD checks it out
# detached and runs that commit's own infra/worker/deploy.sh, as the deploy workflow does. It
# never migrates (only CI does), never resets or cleans the tree, and never switches branches:
# a tree with local edits is logged and left alone. When the deploy fails it checks the old
# commit out again and reruns its deploy.sh. Each run records the outcome in ingest.runs
# (adapter worker-deploy), which the health check reads.
#
# The CI worker job and deploy.sh take the same lock (KESTREL_DEPLOY_LOCK), so a timer run and
# a CI deploy never overlap. A host with worker.disabled still updates; run.sh keeps its jobs off.
set -euo pipefail

main() {
  local root lock marker boot=0 wait py old target err=""
  root="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
  cd "$root"
  lock="${KESTREL_DEPLOY_LOCK:-/tmp/kestrel-deploy.lock}"
  marker="${KESTREL_BOOT_MARKER:-/var/lib/kestrel/boot-pending}"
  wait="${KESTREL_BOOT_LOCK_WAIT:-840}"
  if [ "${1:-}" = "--boot" ]; then boot=1; fi

  exec 9>>"$lock"
  if [ "$boot" -eq 1 ]; then
    if ! flock -w "$wait" 9; then
      log "another deploy held the lock for ${wait}s, skipped"
      return 0
    fi
  elif ! flock -n 9; then
    log "another deploy holds the lock, skipped"
    return 0
  fi
  export KESTREL_DEPLOY_LOCKED=1
  # Whatever happens from here, the boot wait in run.sh ends with this run.
  # shellcheck disable=SC2064 # expand now: $marker is local to main
  trap "rm -f $(printf '%q' "$marker")" EXIT

  # The host's secrets: the database URL the target check and the record need.
  local env_file="${KESTREL_ENV_FILE:-/etc/kestrel/worker.env}"
  if [ -r "$env_file" ]; then
    set -a
    # shellcheck disable=SC1090
    . "$env_file"
    set +a
  fi
  # shellcheck disable=SC2206
  py=(${KESTREL_DEPLOY_PYTHON:-uv run --frozen --no-dev python})
  export KESTREL_REPO="$root"

  old="$(git rev-parse HEAD)"
  if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
    log "local edits in $root, staying at ${old:0:8}:"
    git status --short --untracked-files=no
    record failed "" "local edits in the checkout"
    return 1
  fi
  if ! git fetch --quiet origin main; then
    log "git fetch failed, staying at ${old:0:8}"
    record failed "" "git fetch failed"
    return 1
  fi
  if ! target="$("${py[@]}" -m kestrel_ingest.deploy_target target)" \
    || ! [[ "$target" =~ ^[0-9a-f]{40}$ ]]; then
    log "the target check failed, staying at ${old:0:8}"
    record failed "" "the target check failed"
    return 1
  fi
  if [ "$target" = "$old" ]; then
    log "current at ${old:0:8}"
    record succeeded "$target" ""
    return 0
  fi

  log "${old:0:8} -> ${target:0:8}"
  if ! git checkout --quiet --detach "$target"; then
    log "checkout of ${target:0:8} failed, staying at ${old:0:8}"
    record failed "$target" "checkout failed"
    return 1
  fi
  if ! infra/worker/deploy.sh; then
    err="deploy.sh failed at ${target:0:8}"
    log "$err, back to ${old:0:8}"
    git checkout --quiet --detach "$old"
    infra/worker/deploy.sh || log "the old commit's deploy.sh failed too"
    record failed "$target" "$err"
    return 1
  fi
  log "deployed ${target:0:8}"
  record succeeded "$target" ""
}

log() {
  echo "$(date -u +%FT%TZ) update: $*"
}

# record STATUS TARGET ERROR: one ingest.runs row. A failed record is logged, never fatal.
record() {
  "${py[@]}" -m kestrel_ingest.deploy_target record --status "$1" --target "$2" \
    --from "$old" --error "$3" || log "the run record failed"
}

# Parse the whole script before running it: the checkout replaces this file.
main "$@"
exit $?
