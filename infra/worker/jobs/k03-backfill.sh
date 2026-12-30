#!/usr/bin/env bash
# The one-time K-03 load on the worker server (decisions 0004, 0034, 0043), from /srv/kestrel.
# Started by `infra/worker/job.sh k03-start`, which the worker-job workflow dispatches; never
# by hand against production.
#
#   infra/worker/jobs/k03-backfill.sh [--month YYYY-MM] [--force]
#   infra/worker/jobs/k03-backfill.sh --relink
#   infra/worker/jobs/k03-backfill.sh --loaded-elsewhere
#
# Steps, each logged to /var/log/kestrel/k03-backfill.log:
#   1. preflight  tools, worker.env values, and free disk
#   2. staging    starts the staging Postgres (compose profile `staging`, 127.0.0.1:5433)
#   3. restore    scripts/openstates/restore-dump.sh: the dump to R2, then into staging `os`.
#                 Skipped when the month's manifest exists, unless --force.
#   4. backfill   python -m kestrel_ingest.openstates.backfill --since 2024, os from staging, core
#                 as kestrel_normalizer. A backfill run writes no events and no deliveries (rule 5).
#                 K03_JOBS states load at once (default 3, decision 0075), each with
#                 K03_SESSION_WORKERS sessions at once (default 1, decision 0106). A state with a
#                 succeeded run from this dump is left out (--skip-done, decision 0086), unless
#                 --force. Skipped when it already finished for this month, unless --force.
#   5. report     the size report, /var/lib/kestrel/reports/k03-size-report-<date>.md
#   6. done       touches /var/lib/kestrel/openstates/k03-done, which lets the all-state Open
#                 States runs start (infra/openstates/scheduled-all.sh), then stops staging.
#
# --relink runs only after k03-done exists: it starts staging, re-reads the restored month for
# the states whose vote casts have no person while core now holds their legislators
# (`--unlinked`, decision 0053), for the states loaded before bill versions were read
# (`--missing-versions`, decision 0057), and for the states loaded before sponsors were read
# (`--missing-sponsors`, decision 0111), and for the states with votes stored in a chamber their
# roll-call file does not name (`--misfiled-votes`, decision 0335), and stops staging. It writes
# the person on each cast, the versions and sponsors of each bill, and each vote's chamber, with
# no events. It needs the month's manifest, and writes no report and no marker. With K03_STATES
# it re-reads only those of the named states the four flags pick (decision 0422).
#
# K03_STATES (two-letter codes, space-separated) loads only those states, then stops: no
# report, no month marker, and no k03-done, since the other states are not loaded. The archbox
# runs the load this way (infra/archbox/k03.sh, decision 0086).
#
# --loaded-elsewhere is the handback after the archbox has loaded every state: it needs the
# month's manifest on disk, skips the restore and the backfill, and runs the report and the done
# step here, where the all-state runs check for k03-done.
#
# The month defaults to the newest one with a manifest on disk, else the newest month Open
# States has published (this month, or last month early in a month).
# Status: /var/lib/kestrel/openstates/k03.status holds `running <step> <time>`, `done <time>`, or
# `failed <step> <time>`. A lock allows one run at a time. Safe to run again.
#
# Test overrides: KESTREL_ENV_FILE, K03_STATE_DIR, K03_LOG, K03_REPORT_DIR, OPENSTATES_DUMP_DIR,
# K03_MIN_FREE_GB, K03_DOCKER, K03_RESTORE, K03_RUN, K03_KEEP_STAGING, K03_REQUIRED_TOOLS, K03_JOBS,
# K03_SESSION_WORKERS, K03_STATES.
set -euo pipefail

# Everything is in one function, so bash parses the whole file before it runs: a deploy that
# checks out a new commit while this runs cannot change the steps under it.
main() {
  local root month="" force=0 relink=0 elsewhere=0
  root="$(cd "$(dirname "$0")/../../.." && pwd)"
  while [ $# -gt 0 ]; do
    case "$1" in
      --month)
        month="${2:?--month needs YYYY-MM}"
        shift 2
        ;;
      --force)
        force=1
        shift
        ;;
      --relink)
        relink=1
        shift
        ;;
      --loaded-elsewhere)
        elsewhere=1
        shift
        ;;
      *)
        echo "unknown argument: $1" >&2
        exit 2
        ;;
    esac
  done
  if [ -n "$month" ] && ! [[ "$month" =~ ^[0-9]{4}-[0-9]{2}$ ]]; then
    echo "--month must be YYYY-MM" >&2
    exit 2
  fi
  local s states=() state_args=()
  read -r -a states <<< "${K03_STATES:-}"
  for s in ${states[@]+"${states[@]}"}; do
    if ! [[ "$s" =~ ^[a-z]{2}$ ]]; then
      echo "K03_STATES holds two-letter codes in lower case: $s" >&2
      exit 2
    fi
    state_args+=(--state "$s")
  done
  # K03_STATES narrows --relink to those states (decision 0422), but not --loaded-elsewhere.
  if [ $((relink + elsewhere)) -gt 1 ] || { [ "${#states[@]}" -gt 0 ] && [ "$elsewhere" = 1 ]; }; then
    echo "--relink and --loaded-elsewhere go one at a time, and K03_STATES not with --loaded-elsewhere" >&2
    exit 2
  fi

  local state_dir="${K03_STATE_DIR:-/var/lib/kestrel/openstates}"
  local log="${K03_LOG:-/var/log/kestrel/k03-backfill.log}"
  local report_dir="${K03_REPORT_DIR:-/var/lib/kestrel/reports}"
  local env_file="${KESTREL_ENV_FILE:-/etc/kestrel/worker.env}"
  local docker="${K03_DOCKER:-docker}"
  local restore="${K03_RESTORE:-$root/scripts/openstates/restore-dump.sh}"
  local run="${K03_RUN:-$root/infra/worker/run.sh}"
  local jobs="${K03_JOBS:-3}"
  local session_workers="${K03_SESSION_WORKERS:-1}"
  mkdir -p "$state_dir" "$report_dir" "$(dirname "$log")"
  exec >> "$log" 2>&1

  local status_file="$state_dir/k03.status"
  exec 7> "$state_dir/k03.lock"
  if ! flock -n 7; then
    echo "$(ts) k03: another run holds the lock; nothing started"
    exit 0
  fi
  echo $$ > "$state_dir/k03.pid"

  STEP=preflight
  STATUS_FILE="$status_file"
  trap on_exit EXIT
  echo "$(ts) k03: started (pid $$, commit $(git -C "$root" rev-parse --short HEAD 2> /dev/null || echo unknown))"

  if [ "$relink" = 1 ] && [ ! -e "$state_dir/k03-done" ]; then
    echo "$(ts) k03: --relink waits for the load to finish ($state_dir/k03-done)"
    STEP=already
    return 0
  fi
  if [ "$relink" = 0 ] && [ -e "$state_dir/k03-done" ] && [ "$force" = 0 ]; then
    echo "$(ts) k03: already done ($state_dir/k03-done); pass --force to run again"
    STEP=already
    return 0
  fi

  # worker.env holds the URLs and R2 keys. run.sh would load it again over the overrides below,
  # so this loads it once and hands run.sh an empty env file.
  if [ -r "$env_file" ]; then
    set -a
    # shellcheck disable=SC1090
    . "$env_file"
    set +a
  fi
  export PATH="/usr/local/bin:$PATH"
  local missing=()
  local var tool
  for var in STAGING_DATABASE_URL STAGING_POSTGRES_PASSWORD KESTREL_NORMALIZER_DATABASE_URL \
    KESTREL_BOT_DOMAIN SCRAPER_CONTACT_EMAIL R2_ACCOUNT_ID R2_ACCESS_KEY_ID R2_SECRET_ACCESS_KEY \
    R2_BUCKET; do
    [ -n "${!var:-}" ] || missing+=("$var")
  done
  if [ "${#missing[@]}" -gt 0 ]; then
    echo "$(ts) k03: set in $env_file: ${missing[*]}"
    return 1
  fi
  case "$STAGING_DATABASE_URL" in
    *@127.0.0.1:5433/* | *@localhost:5433/*) ;;
    *)
      echo "$(ts) k03: STAGING_DATABASE_URL must be the staging container on 127.0.0.1:5433"
      return 1
      ;;
  esac
  for tool in ${K03_REQUIRED_TOOLS:-curl pg_restore psql uv}; do
    command -v "$tool" > /dev/null || {
      echo "$(ts) k03: $tool is not installed"
      return 1
    }
  done

  local dump_dir="${OPENSTATES_DUMP_DIR:-/var/lib/kestrel/openstates}"
  mkdir -p "$dump_dir"
  if [ -z "$month" ]; then
    month="$(newest_manifest_month "$dump_dir")"
  fi
  if [ -z "$month" ]; then
    month="$(newest_published_month)" || {
      echo "$(ts) k03: no Open States dump found for this month or last month"
      return 1
    }
  fi
  local name="${month}-public.pgdump"
  local dump="$dump_dir/$name"
  local manifest="$dump.manifest.json"
  local backfilled="$state_dir/k03-backfill-$month.done"
  echo "$(ts) k03: month $month"

  # The dump is about 11 GB and the restored tables several times that (decision 0043).
  local need_gb="${K03_MIN_FREE_GB:-60}" free_gb
  if [ ! -s "$manifest" ] || [ "$force" = 1 ]; then
    if [ ! -s "$dump" ] && [ "$need_gb" -gt 0 ]; then
      need_gb=$((need_gb + 11))
    fi
    free_gb="$(df -Pk "$dump_dir" | awk 'NR == 2 { print int($4 / 1048576) }')"
    echo "$(ts) k03: ${free_gb} GiB free in $dump_dir; the restore needs ${need_gb} GiB"
    if [ "$free_gb" -lt "$need_gb" ]; then
      echo "$(ts) k03: not enough disk; free space or attach a data disk first"
      return 1
    fi
  fi

  STEP=staging
  status "running staging"
  "$docker" compose --env-file "$env_file" -f "$root/infra/docker-compose.worker.yml" \
    --profile staging up -d --wait staging

  STEP=restore
  if [ "$relink" = 1 ] && [ ! -s "$manifest" ]; then
    echo "$(ts) k03: --relink needs $manifest; nothing to re-read"
    return 1
  fi
  if [ "$elsewhere" = 1 ] && [ ! -s "$manifest" ]; then
    echo "$(ts) k03: --loaded-elsewhere needs $manifest for the report"
    return 1
  fi
  if [ -s "$manifest" ] && { [ "$force" = 0 ] || [ "$relink" = 1 ] || [ "$elsewhere" = 1 ]; }; then
    echo "$(ts) k03: restore skipped; $manifest exists"
  else
    status "running restore"
    local args=(--month "$month")
    # A dump already downloaded in full is passed as a file, so curl does not ask for a range
    # past its end.
    if [ -s "$dump" ] && [ "$(stat -c %s "$dump" 2> /dev/null || stat -f %z "$dump")" = \
      "$(remote_size "https://data.openstates.org/postgres/monthly/$name")" ]; then
      args=(--file "$dump")
    fi
    OPENSTATES_DUMP_DIR="$dump_dir" "$restore" "${args[@]}"
    rm -f "$backfilled"
  fi

  # Open States rows come from staging; core is written as kestrel_normalizer (decision 0004).
  export OS_DATABASE_URL="$STAGING_DATABASE_URL"
  export DATABASE_URL="$KESTREL_NORMALIZER_DATABASE_URL"
  STEP=backfill
  if [ "$relink" = 1 ]; then
    STEP=relink
    status "running relink"
    KESTREL_ENV_FILE=/dev/null "$run" python -m kestrel_ingest.openstates.backfill \
      --manifest "$manifest" --since 2024 --jobs "$jobs" \
      --session-workers "$session_workers" --unlinked --missing-versions --missing-sponsors \
      --misfiled-votes ${state_args[@]+"${state_args[@]}"}
    echo "$(ts) k03: relink done"
    STEP="done"
    stop_staging "$docker" "$env_file" "$root"
    return 0
  elif [ "$elsewhere" = 1 ]; then
    echo "$(ts) k03: backfill skipped; it was loaded elsewhere (decision 0086)"
    touch "$backfilled"
  elif [ -e "$backfilled" ] && [ "$force" = 0 ] && [ "${#states[@]}" = 0 ]; then
    echo "$(ts) k03: backfill skipped; it finished for $month"
  else
    status "running backfill"
    local skip=(--skip-done)
    [ "$force" = 0 ] || skip=()
    KESTREL_ENV_FILE=/dev/null "$run" python -m kestrel_ingest.openstates.backfill \
      --manifest "$manifest" --since 2024 --jobs "$jobs" \
      --session-workers "$session_workers" ${skip[@]+"${skip[@]}"} ${state_args[@]+"${state_args[@]}"}
    if [ "${#states[@]}" -gt 0 ]; then
      echo "$(ts) k03: loaded ${states[*]}; the report and k03-done wait for every state"
      STEP="done"
      stop_staging "$docker" "$env_file" "$root"
      return 0
    fi
    touch "$backfilled"
  fi

  STEP=report
  status "running report"
  local report
  report="$report_dir/k03-size-report-$(date -u +%Y-%m-%d).md"
  KESTREL_ENV_FILE=/dev/null "$run" python -m kestrel_ingest.openstates.report \
    --manifest "$manifest" --out "$report"
  echo "$(ts) k03: size report at $report"

  STEP="done"
  touch "$state_dir/k03-done"
  echo "$(ts) k03: done; the all-state Open States runs start at the next hourly check"
  stop_staging "$docker" "$env_file" "$root"
}

stop_staging() {
  if [ "${K03_KEEP_STAGING:-0}" != 1 ]; then
    # Frees its memory for the scrapers. The data stays in /var/lib/kestrel/staging-pg.
    "$1" compose --env-file "$2" -f "$3/infra/docker-compose.worker.yml" \
      --profile staging stop staging || true
  fi
}

ts() { date -u +%Y-%m-%dT%H:%M:%SZ; }

status() { echo "$1 $(ts)" > "$STATUS_FILE"; }

# shellcheck disable=SC2317,SC2329 # the EXIT trap calls it (SC2317 before shellcheck 0.10)
on_exit() {
  local rc=$?
  if [ "$rc" -eq 0 ] && [ "$STEP" = already ]; then
    return 0
  elif [ "$rc" -eq 0 ] && [ "$STEP" = "done" ]; then
    status "done"
  else
    status "failed $STEP"
    echo "$(ts) k03: failed at $STEP (exit $rc)"
  fi
}

# The newest YYYY-MM with a finished restore on disk, or nothing.
newest_manifest_month() {
  local f newest=""
  for f in "$1"/*-public.pgdump.manifest.json; do
    [ -e "$f" ] || continue
    f="$(basename "$f")"
    f="${f%-public.pgdump.manifest.json}"
    [[ "$f" =~ ^[0-9]{4}-[0-9]{2}$ ]] || continue
    if [[ "$f" > "$newest" ]]; then newest="$f"; fi
  done
  echo "$newest"
}

user_agent() {
  echo "Kestrel/$(git -C "$(dirname "$0")" rev-parse --short HEAD 2> /dev/null || echo 0) (+https://${KESTREL_BOT_DOMAIN}/bot; ${SCRAPER_CONTACT_EMAIL})"
}

# Content-Length of a URL, or nothing.
remote_size() {
  curl -fsIL -A "$(user_agent)" "$1" 2> /dev/null \
    | tr -d '\r' | awk 'tolower($1) == "content-length:" { n = $2 } END { print n }'
}

# This month's dump if Open States has published it, else last month's.
newest_published_month() {
  local m
  for m in "$(date -u +%Y-%m)" "$(date -u -d "$(date -u +%Y-%m-01) -1 month" +%Y-%m 2> /dev/null ||
    date -u -v1d -v-1m +%Y-%m)"; do
    if [ -n "$(remote_size "https://data.openstates.org/postgres/monthly/${m}-public.pgdump")" ]; then
      echo "$m"
      return 0
    fi
  done
  return 1
}

main "$@"
exit
