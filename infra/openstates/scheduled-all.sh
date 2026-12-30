#!/usr/bin/env bash
# Hourly Open States runs for every scheduled state, from cron on the worker server (K-06,
# decisions 0014, 0043, and 0045):
#   infra/openstates/scheduled-all.sh
# Each state goes through infra/openstates/scheduled-run.sh, which keeps its own lock and its
# own pace (`live due`: every 6 hours in session, daily out of session), and logs to
# /var/log/kestrel/openstates-<abbr>.log.
#
# - Oregon runs at every pass, as it did on its own cron line before, outside the cap and
#   before the gate.
# - Every other state waits for /var/lib/kestrel/openstates/k03-done: its live runs start only
#   after the K-03 load has put its history in core. The state's first live run is then a
#   silent baseline (`live run` finds no cursor and a backfill run), because the dump and the
#   live os database give the same bills and roll calls different Open States ids; it sends no
#   alerts for history (rule 5, decision 0043).
# - At most OPENSTATES_MAX_PARALLEL (default 2) of the other states run at once. A run holds a
#   slot lock for as long as it lasts, across passes. When no slot frees up within
#   OPENSTATES_SLOT_WAIT seconds (default 120), the pass stops and the next one starts at the
#   state it stopped on, so a long scrape never starves the states after it.
# - New York and Virginia need an API key their legislature issues (decision 0045). Each runs
#   only when its key is in OPENSTATES_KEYS_FILE (default
#   /var/lib/kestrel/openstates-keys.env, written by the deploy workflow), else the pass logs
#   "skipped: no key" for it. This script only checks that the key is there; it never loads the
#   file or prints a value. The scraper container reads it (infra/docker-compose.worker.yml).
#   Their first live run is a silent baseline too.
# - Old scrapelib cache files (OPENSTATES_CACHE_DAYS, default 2) are deleted: the scrapers write
#   the cache on every run and never read it.
#
# Not scheduled, with the reason:
#   wa  robots.txt disallows the scraper's hosts; the fast adapter is the live source (0014)
#   dc  lims.dccouncil.gov/robots.txt disallows every path for every agent (0045)
#   ca  the scraper reads a MySQL copy of the Legislature's downloads, which the image lacks
#
# Scheduled with a known risk: ga fetches its SOAP service definitions over plain HTTP, a URL
# fixed in the scraper code (decision 0043).
#
# Test overrides: OPENSTATES_SCHEDULED_RUN, OPENSTATES_K03_DONE, KESTREL_LOG_DIR,
# OPENSTATES_KEYS_FILE.
set -euo pipefail

# Scrapers per state at the pinned OPENSTATES_SCRAPERS_SHA (infra/openstates/Dockerfile): `bills
# votes` where the state has a separate votes scraper, else `bills`, whose bills carry their
# votes. The keyed states (key_var) carry their votes in their bills too.
STATES=(
  "al bills" "ak bills" "az bills" "ar bills" "co bills" "ct bills votes" "de bills"
  "fl bills" "ga bills" "hi bills" "id bills" "il bills" "in bills" "ia bills votes"
  "ks bills votes" "ky bills" "la bills" "me bills" "md bills votes" "ma bills votes" "mi bills"
  "mn bills" "ms bills" "mo bills" "mt bills" "ne bills" "nv bills" "nh bills" "nj bills"
  "nm bills votes" "ny bills" "nc bills" "nd bills" "oh bills" "ok bills" "pa bills" "ri bills"
  "sc bills" "sd bills" "tn bills" "tx bills votes" "ut bills" "vt bills" "va bills" "wv bills"
  "wi bills" "wy bills" "pr bills votes"
)
OREGON="or bills votes"

main() {
  local root env_file
  root="$(cd "$(dirname "$0")/../.." && pwd)"
  env_file="${KESTREL_ENV_FILE:-/etc/kestrel/worker.env}"
  if [ -r "$env_file" ]; then
    set -a
    # shellcheck disable=SC1090
    . "$env_file"
    set +a
  fi
  local runner="${OPENSTATES_SCHEDULED_RUN:-$root/infra/openstates/scheduled-run.sh}"
  local scrape_dir="${OPENSTATES_SCRAPE_DIR:-/var/lib/kestrel/openstates-scrape}"
  local gate="${OPENSTATES_K03_DONE:-/var/lib/kestrel/openstates/k03-done}"
  local log_dir="${KESTREL_LOG_DIR:-/var/log/kestrel}"
  local max="${OPENSTATES_MAX_PARALLEL:-2}"
  local wait_for="${OPENSTATES_SLOT_WAIT:-120}"
  local cache_days="${OPENSTATES_CACHE_DAYS:-2}"
  local keys_file="${OPENSTATES_KEYS_FILE:-/var/lib/kestrel/openstates-keys.env}"
  [[ "$max" =~ ^[1-9][0-9]*$ ]] || { echo "OPENSTATES_MAX_PARALLEL must be a positive number" >&2; exit 2; }
  [[ "$wait_for" =~ ^[0-9]+$ ]] || { echo "OPENSTATES_SLOT_WAIT must be a number" >&2; exit 2; }

  if [ -d "$scrape_dir/_cache" ] && [[ "$cache_days" =~ ^[0-9]+$ ]]; then
    find "$scrape_dir/_cache" -type f -mtime "+$cache_days" -delete 2> /dev/null || true
  fi

  # shellcheck disable=SC2086 # the scraper names split on purpose
  launch $OREGON
  if [ ! -e "$gate" ]; then
    echo "$(ts) openstates: only Oregon; the others wait for $gate (K-03)"
    return 0
  fi

  # Start at the state the last pass stopped on.
  local cursor_file="$scrape_dir/.all-cursor" start=0 i n="${#STATES[@]}"
  local next
  next="$(cat "$cursor_file" 2> /dev/null || true)"
  for ((i = 0; i < n; i++)); do
    if [ "${STATES[$i]%% *}" = "$next" ]; then start=$i; fi
  done
  local k entry var
  for ((k = 0; k < n; k++)); do
    entry="${STATES[$(((start + k) % n))]}"
    if var="$(key_var "${entry%% *}")" && ! has_key "$var" "$keys_file"; then
      echo "$(ts) openstates ${entry%% *}: skipped: no key ($var in $keys_file)"
      continue
    fi
    if ! take_slot; then
      echo "${entry%% *}" > "$cursor_file"
      echo "$(ts) openstates: all $max slots busy; the next pass starts at ${entry%% *}"
      return 0
    fi
    # shellcheck disable=SC2086
    launch $entry
    exec 8>&-  # the run holds the slot now
  done
  rm -f "$cursor_file"
}

ts() { date -u +%Y-%m-%dT%H:%M:%SZ; }

# The variable a state's pinned scraper reads its API key from (decision 0045). Fails for a
# state that needs no key.
key_var() {
  case "$1" in
    in) echo INDIANA_API_KEY ;;
    ny) echo NEW_YORK_API_KEY ;;
    va) echo VA_API_KEY ;;
    *) return 1 ;;
  esac
}

# Whether the keys file has a non-empty value for the variable. Reads the file as text, never
# sources it, and prints nothing.
has_key() {
  [ -r "$2" ] && grep -Eq "^$1=[^[:space:]]+\$" "$2"
}

# Starts scheduled-run.sh for one state in the background. Its output goes to the state's own
# log; fd 8 (a slot lock, when one is held) passes to it, so the slot stays taken until it ends.
launch() {
  local abbr="$1"
  if [ "$abbr" = wa ]; then
    return 0  # never: decision 0014
  fi
  "$runner" "$@" >> "$log_dir/openstates-$abbr.log" 2>&1 < /dev/null &
}

# Takes a free slot on fd 8, waiting up to $wait_for seconds. Each slot is a lock file, so the
# cap holds across passes, and a slot frees itself when its run exits, even after a crash.
take_slot() {
  local waited=0 s
  while :; do
    for ((s = 0; s < max; s++)); do
      exec 8> "$scrape_dir/.slot-$s"
      if flock -n 8; then
        return 0
      fi
      exec 8>&-
    done
    if [ "$waited" -ge $((wait_for * 5)) ]; then
      return 1
    fi
    sleep 0.2
    waited=$((waited + 1))
  done
}

main "$@"
exit
