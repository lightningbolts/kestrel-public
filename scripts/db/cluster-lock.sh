# Sourced by the scripts that load schema.sql or run migrations. Roles live in the whole
# Postgres cluster, not one database, so two checkouts (git worktrees) that migrate at the same
# time collide on them ("tuple concurrently updated"). This takes one lock per host for the
# rest of the calling script. A script called by another that holds the lock skips it.
# Where flock exists (Linux, so the archbox runners), it serializes this script's callers first:
# the kernel drops the lock when the process exits, so it can never go stale. The mkdir lock below
# still runs, so a checkout of an older commit, which takes only that one, is kept out too. Without
# flock, two waiters could both see a dead owner, and one could remove the lock a third had just
# taken (decision 0119). mkdir is atomic and works the same on macOS and Linux.
if [ -z "${KESTREL_CLUSTER_LOCK_HELD:-}" ]; then
  if command -v flock > /dev/null 2>&1; then
    exec 9> "${TMPDIR:-/tmp}/kestrel-db-cluster.flock"
    if ! flock -n 9; then
      echo "waiting for another checkout's database work" >&2
      flock 9
    fi
  fi
  _lock="${TMPDIR:-/tmp}/kestrel-db-cluster.lock"
  _waited=0
  until mkdir "$_lock" 2>/dev/null; do
    _owner="$(cat "$_lock/pid" 2>/dev/null || true)"
    if [ -n "$_owner" ] && ! kill -0 "$_owner" 2>/dev/null; then
      rm -rf "$_lock"  # left by a process that no longer runs
      continue
    fi
    # No pid a minute after the folder was made: its owner died between mkdir and writing the pid,
    # for example when a full /tmp refused the write (2026-12-03, decision 0475). A live owner
    # writes its pid at once, so a younger folder is still waited on.
    if [ -z "$_owner" ] && [ -n "$(find "$_lock" -maxdepth 0 -mmin +1 2>/dev/null)" ]; then
      rm -rf "$_lock"
      continue
    fi
    if [ "$_waited" = 0 ]; then echo "waiting for another checkout's database work (pid $_owner)" >&2; fi
    _waited=1
    sleep 1
  done
  # Remove the folder on any exit from here on, so a failed pid write cannot leave it behind.
  trap 'rm -rf "$_lock"' EXIT
  if ! echo $$ > "$_lock/pid"; then
    echo "cannot write $_lock/pid" >&2
    exit 1
  fi
  export KESTREL_CLUSTER_LOCK_HELD=1
fi
