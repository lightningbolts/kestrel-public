#!/usr/bin/env bash
# Named jobs on the worker server, for the worker-job workflow (decision 0043):
#   infra/worker/job.sh <name>
# Only the names below run. Nothing else is accepted, and no name takes arguments, so the
# workflow can never pass a command through.
#   k03-start        starts the K-03 load (infra/worker/jobs/k03-backfill.sh) detached from the
#                    SSH session, and prints its PID
#   k03-status       the K-03 status file, whether it is running, its log tail, and free disk
#   k03-stop         stops a running K-03 load (the job and its loader processes) and marks it
#                    stopped, so the archbox can take the load over (decision 0086); staging
#                    keeps its restored data
#   k03-finish       after the archbox has loaded every state, writes the size report and
#                    k03-done here (k03-backfill.sh --loaded-elsewhere, decision 0086), detached
#   k03-relink       after the K-03 load, links the vote casts of states loaded before their
#                    legislators (k03-backfill.sh --relink, decision 0053), detached
#   people-start     loads the legislators of every state from openstates/people now, detached
#                    (the daily cron run does the same); prints its PID
#   people-status    whether the legislator load is running, and its log tail
#   legislators-start  loads the members of Congress from congress-legislators now, detached
#   committees-start   loads every state's and Congress's committees and seats now, detached
#                      (K-171, decision 0264); people-status follows it
#   congress-votes-backfill-start  loads the 119th Congress's 2025 roll calls (House and
#                    Senate) as a backfill run, no events (congress.live votes-backfill 119 1,
#                    K-343, decision 0415), detached under its own lock; the live votes runner
#                    keeps running; prints its PID; its log is votes-backfill.log
#   retired-people-start  loads every state's former members and links their casts now,
#                      detached (K-220, decision 0300; the Sunday cron run does the same)
#                    (the daily cron run does the same, decision 0109); prints its PID
#   legislators-status  whether that load is running, and its log tail
#   text-backfill    queues a text job for every stored version with no text yet
#                    (kestrel_ingest.text.backfill, decisions 0046 and 0057); prints the count
#   text-sections    queues versions whose text is stored but has no section past the title, so the
#                    text worker splits them again with no new fetch (decision 0056)
#   text-retry-dead  text-backfill that also queues versions whose last text job is dead, after a
#                    fix to the reading (text.backfill --retry-dead, decision 0077)
#   orders-start     reads every executive order list and the full text of every order not yet
#                    read (kestrel_ingest.orders all --text-limit 5000, decision 0071), detached,
#                    under the daily cron run's lock; prints its PID
#   orders-status    whether that read is running, and its log tail
#   rcw-start        reads the Revised Code of Washington from the Code Reviser (kestrel_ingest
#                    .statutes rcw, decision 0599), detached, under the weekly cron run's lock;
#                    the first read takes about 15 hours; prints its PID
#   rcw-status       whether that read is running, and its log tail
#   us-code-start    reads the United States Code (kestrel_ingest.statutes us-code, K-561,
#                    decision 0602), detached, under the same weekly cron run's lock; prints its
#                    PID
#   us-code-status   whether that read is running, and its log tail
#   fiscal-start     reads OFM's fiscal note list and every package PDF not yet read
#                    (kestrel_ingest.fiscal.live --pdf-limit 10000, decision 0112), detached,
#                    under the daily cron run's lock; the first read of a biennium writes no
#                    events (rule 5); prints its PID
#   fiscal-status    whether that read is running, and its log tail
#   census-population-start  loads the 120th Congress districts (tiger-cd --year 2026
#                    --congress 120, decision 0085), New Hampshire's SLD map
#                    (tiger-sld --year 2026 --state nh), its floterial House districts
#                    (nh-floterial, K-606), then district population: the 2020 Census count
#                    and the Vintage 2025 estimate (census-population, decision 0084),
#                    detached; about 1.3 GB of Census zips, one state at a time, after 10 MB
#                    of estimates files; prints its PID
#   census-population-status  whether that load is running, and its log tail
#   scrapers-status  which keyed states have their key (names only, decision 0045), and recent
#                    lines from the Open States run logs
# Test overrides: K03_STATE_DIR, K03_LOG, K03_REPORT_DIR, KESTREL_LOG_DIR, OPENSTATES_KEYS_FILE,
# PEOPLE_LOCK, LEGISLATORS_LOCK, ORDERS_LOCK, FISCAL_LOCK, CENSUS_LOCK, VOTES_BACKFILL_LOCK.
set -euo pipefail
root="$(cd "$(dirname "$0")/../.." && pwd)"
state_dir="${K03_STATE_DIR:-/var/lib/kestrel/openstates}"
log="${K03_LOG:-/var/log/kestrel/k03-backfill.log}"
report_dir="${K03_REPORT_DIR:-/var/lib/kestrel/reports}"
log_dir="${KESTREL_LOG_DIR:-/var/log/kestrel}"
keys_file="${OPENSTATES_KEYS_FILE:-/var/lib/kestrel/openstates-keys.env}"
people_lock="${PEOPLE_LOCK:-/tmp/kestrel-people.lock}"
legislators_lock="${LEGISLATORS_LOCK:-/tmp/kestrel-legislators.lock}"
orders_lock="${ORDERS_LOCK:-/tmp/kestrel-orders.lock}"
rcw_lock="${RCW_LOCK:-/tmp/kestrel-statutes-rcw.lock}"
us_code_lock="${US_CODE_LOCK:-/tmp/kestrel-statutes-us-code.lock}"
fiscal_lock="${FISCAL_LOCK:-/tmp/kestrel-fiscal.lock}"
census_lock="${CENSUS_LOCK:-/tmp/kestrel-census.lock}"
votes_backfill_lock="${VOTES_BACKFILL_LOCK:-/tmp/kestrel-votes-backfill.lock}"
prior_session_lock="${PRIOR_SESSION_LOCK:-/tmp/kestrel-prior-session.lock}"
hearings_backfill_lock="${HEARINGS_BACKFILL_LOCK:-/tmp/kestrel-hearings-backfill.lock}"
names="k03-start k03-status k03-stop k03-finish k03-relink people-start people-status committees-start retired-people-start congress-votes-backfill-start legislators-start legislators-status orders-start orders-status rcw-start rcw-status us-code-start us-code-status fiscal-start fiscal-status text-backfill text-sections text-retry-dead census-population-start census-population-status prior-session-start prior-session-status hearings-backfill-start hearings-backfill-status scrapers-status"

usage() {
  echo "usage: job.sh <name>, one of: $names" >&2
  exit 2
}

[ $# -eq 1 ] || usage

k03_pid() {  # prints the PID of a live K-03 run, or nothing
  local pid
  pid="$(cat "$state_dir/k03.pid" 2> /dev/null || true)"
  if [[ "$pid" =~ ^[0-9]+$ ]] && kill -0 "$pid" 2> /dev/null; then
    echo "$pid"
  fi
}

# Starts a command detached from the SSH session (setsid, nohup, no descriptor left open on the
# session), so ssh returns at once, appending its output to the log named first.
detach() {
  local out="$1"
  shift
  setsid nohup "$@" < /dev/null >> "$out" 2>&1 &
  echo $!
}

case "$1" in
  k03-stop)
    pid="$(k03_pid)"
    if [ -z "$pid" ]; then
      echo "k03 is not running; nothing to stop"
      exit 0
    fi
    # k03-start runs the job under setsid, so the job leads its own process group, which holds
    # the loader and its --jobs processes. Never signal the group this script runs in.
    pgid="$(ps -o pgid= -p "$pid" | tr -d ' ')"
    if [ -n "$pgid" ] && [ "$pgid" != "$(ps -o pgid= -p $$ | tr -d ' ')" ]; then
      kill -TERM -- "-$pgid" 2> /dev/null || true
    else
      pgid=""
      kill -TERM "$pid" 2> /dev/null || true
    fi
    # The loader rolls back and closes its runs on TERM (decision 0136), after the job shell
    # has exited, so wait for the whole group: it holds the job lock until it is gone.
    k03_alive() {
      { [ -n "$pgid" ] && pgrep -g "$pgid" > /dev/null 2>&1; } || kill -0 "$pid" 2> /dev/null
    }
    for _ in $(seq 1 60); do
      k03_alive || break
      sleep 1
    done
    if k03_alive; then
      echo "k03 (pid $pid) or a loader of its group is still running 60 seconds after TERM; dispatch k03-status"
      exit 1
    fi
    echo "stopped $(date -u +%Y-%m-%dT%H:%M:%SZ)" > "$state_dir/k03.status"
    echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) k03: stopped by k03-stop" >> "$log"
    echo "k03 stopped (pid $pid). A state it was loading has no succeeded run, so the next load"
    echo "reads it again; staging keeps its data for k03-finish and k03-relink."
    ;;
  k03-finish)
    pid="$(k03_pid)"
    if [ -n "$pid" ]; then
      echo "k03 is running here (pid $pid); dispatch k03-stop first"
      exit 0
    fi
    if [ -e "$state_dir/k03-done" ]; then
      echo "k03-done is already present; nothing to finish"
      exit 0
    fi
    mkdir -p "$state_dir" "$(dirname "$log")"
    pid="$(detach /dev/null "$root/infra/worker/jobs/k03-backfill.sh" --loaded-elsewhere)"
    echo "k03 finish started (pid $pid) at commit $(git -C "$root" rev-parse --short HEAD)"
    echo "Dispatch k03-status to follow it."
    ;;
  k03-relink)
    pid="$(k03_pid)"
    if [ -n "$pid" ]; then
      echo "k03 is running (pid $pid); relink after it finishes"
      exit 0
    fi
    if [ ! -e "$state_dir/k03-done" ]; then
      echo "k03-done is absent; relink after the load finishes"
      exit 0
    fi
    mkdir -p "$state_dir" "$(dirname "$log")"
    pid="$(detach /dev/null "$root/infra/worker/jobs/k03-backfill.sh" --relink)"
    echo "k03 relink started (pid $pid) at commit $(git -C "$root" rev-parse --short HEAD)"
    echo "Dispatch k03-status to follow it."
    ;;
  people-start)
    mkdir -p "$log_dir"
    # The same lock as the daily cron run, so the two never overlap.
    pid="$(detach "$log_dir/people.log" flock -n "$people_lock" "$root/infra/worker/run.sh" \
      python -m kestrel_ingest.backfill people-all)"
    sleep 2
    if kill -0 "$pid" 2> /dev/null; then
      echo "people load started (pid $pid) at commit $(git -C "$root" rev-parse --short HEAD)"
    else
      echo "people load did not start: another run holds $people_lock, or it failed at once"
    fi
    echo "Dispatch people-status to follow it."
    ;;
  retired-people-start)
    mkdir -p "$log_dir"
    # The people lock, so it never runs beside people-all or the committees runs.
    pid="$(detach "$log_dir/people.log" flock -n "$people_lock" \
      "$root/infra/worker/run.sh" python -m kestrel_ingest.backfill retired-people)"
    sleep 2
    if kill -0 "$pid" 2> /dev/null; then
      echo "retired people load started (pid $pid) at commit $(git -C "$root" rev-parse --short HEAD)"
    else
      echo "retired people load did not start: another run holds $people_lock, or it failed at once"
    fi
    echo "Dispatch people-status to follow it."
    ;;
  congress-votes-backfill-start)
    mkdir -p "$log_dir"
    # Its own lock, not the live runner's: the live votes runner reads only the current session
    # and keeps running beside it.
    pid="$(detach "$log_dir/votes-backfill.log" flock -n "$votes_backfill_lock" \
      "$root/infra/worker/run.sh" python -m kestrel_ingest.congress.live votes-backfill 119 1)"
    sleep 2
    if kill -0 "$pid" 2> /dev/null; then
      echo "Congress 2025 roll call load started (pid $pid) at commit $(git -C "$root" rev-parse --short HEAD)"
    else
      echo "Congress 2025 roll call load did not start: another run holds $votes_backfill_lock, or it failed at once"
    fi
    echo "Its log: $log_dir/votes-backfill.log"
    ;;
  committees-start)
    mkdir -p "$log_dir"
    # The people lock, so it never runs beside people-all or the daily committees run.
    pid="$(detach "$log_dir/people.log" flock -n "$people_lock" sh -c \
      "'$root/infra/worker/run.sh' python -m kestrel_ingest.backfill committees; '$root/infra/worker/run.sh' python -m kestrel_ingest.backfill congress-committees")"
    sleep 2
    if kill -0 "$pid" 2> /dev/null; then
      echo "committees load started (pid $pid) at commit $(git -C "$root" rev-parse --short HEAD)"
    else
      echo "committees load did not start: another run holds $people_lock, or it failed at once"
    fi
    echo "Dispatch people-status to follow it."
    ;;
  legislators-start)
    mkdir -p "$log_dir"
    # The same lock as the daily cron run, so the two never overlap.
    pid="$(detach "$log_dir/legislators.log" flock -n "$legislators_lock" \
      "$root/infra/worker/run.sh" python -m kestrel_ingest.backfill legislators)"
    sleep 2
    if kill -0 "$pid" 2> /dev/null; then
      echo "legislators load started (pid $pid) at commit $(git -C "$root" rev-parse --short HEAD)"
    else
      echo "legislators load did not start: another run holds $legislators_lock, or it failed at once"
    fi
    echo "Dispatch legislators-status to follow it."
    ;;
  legislators-status)
    if flock -n "$legislators_lock" true 2> /dev/null; then
      echo "== legislators load: not running"
    else
      echo "== legislators load: running"
    fi
    echo "== last 40 lines of $log_dir/legislators.log"
    tail -n 40 "$log_dir/legislators.log" 2> /dev/null || echo "(no log yet)"
    ;;
  orders-start)
    mkdir -p "$log_dir"
    # The same lock as the daily cron run, so the two never overlap.
    pid="$(detach "$log_dir/orders.log" flock -n "$orders_lock" "$root/infra/worker/run.sh" \
      python -m kestrel_ingest.orders all --text-limit 5000)"
    sleep 2
    if kill -0 "$pid" 2> /dev/null; then
      echo "orders read started (pid $pid) at commit $(git -C "$root" rev-parse --short HEAD)"
    else
      echo "orders read did not start: another run holds $orders_lock, or it failed at once"
    fi
    echo "Dispatch orders-status to follow it."
    ;;
  orders-status)
    if flock -n "$orders_lock" true 2> /dev/null; then
      echo "== orders read: not running"
    else
      echo "== orders read: running"
    fi
    echo "== last 80 lines of $log_dir/orders.log"
    tail -n 80 "$log_dir/orders.log" 2> /dev/null || echo "(no log yet)"
    ;;
  rcw-start)
    mkdir -p "$log_dir"
    # The same lock as the weekly RCW cron run, so the two never overlap.
    pid="$(detach "$log_dir/statutes-rcw.log" flock -n "$rcw_lock" "$root/infra/worker/run.sh" \
      python -m kestrel_ingest.statutes rcw)"
    sleep 2
    if kill -0 "$pid" 2> /dev/null; then
      echo "RCW read started (pid $pid) at commit $(git -C "$root" rev-parse --short HEAD)"
    else
      echo "RCW read did not start: another run holds $rcw_lock, or it failed at once"
    fi
    echo "Dispatch rcw-status to follow it."
    ;;
  rcw-status)
    if flock -n "$rcw_lock" true 2> /dev/null; then
      echo "== RCW read: not running"
    else
      echo "== RCW read: running"
    fi
    echo "== last 40 lines of $log_dir/statutes-rcw.log"
    tail -n 40 "$log_dir/statutes-rcw.log" 2> /dev/null || echo "(no log yet)"
    ;;
  us-code-start)
    mkdir -p "$log_dir"
    # The same lock as the weekly U.S. Code cron run, so the two never overlap.
    pid="$(detach "$log_dir/statutes-us-code.log" flock -n "$us_code_lock" "$root/infra/worker/run.sh" \
      python -m kestrel_ingest.statutes us-code)"
    sleep 2
    if kill -0 "$pid" 2> /dev/null; then
      echo "U.S. Code read started (pid $pid) at commit $(git -C "$root" rev-parse --short HEAD)"
    else
      echo "U.S. Code read did not start: another run holds $us_code_lock, or it failed at once"
    fi
    echo "Dispatch us-code-status to follow it."
    ;;
  us-code-status)
    if flock -n "$us_code_lock" true 2> /dev/null; then
      echo "== U.S. Code read: not running"
    else
      echo "== U.S. Code read: running"
    fi
    echo "== last 40 lines of $log_dir/statutes-us-code.log"
    tail -n 40 "$log_dir/statutes-us-code.log" 2> /dev/null || echo "(no log yet)"
    ;;
  fiscal-start)
    mkdir -p "$log_dir"
    # The same lock as the daily cron run, so the two never overlap.
    pid="$(detach "$log_dir/fiscal.log" flock -n "$fiscal_lock" "$root/infra/worker/run.sh" \
      python -m kestrel_ingest.fiscal.live --pdf-limit 10000)"
    sleep 2
    if kill -0 "$pid" 2> /dev/null; then
      echo "fiscal note read started (pid $pid) at commit $(git -C "$root" rev-parse --short HEAD)"
    else
      echo "fiscal note read did not start: another run holds $fiscal_lock, or it failed at once"
    fi
    echo "Dispatch fiscal-status to follow it."
    ;;
  fiscal-status)
    if flock -n "$fiscal_lock" true 2> /dev/null; then
      echo "== fiscal note read: not running"
    else
      echo "== fiscal note read: running"
    fi
    echo "== last 80 lines of $log_dir/fiscal.log"
    tail -n 80 "$log_dir/fiscal.log" 2> /dev/null || echo "(no log yet)"
    ;;
  census-population-start)
    mkdir -p "$log_dir"
    # Loads the newest congressional plan, then New Hampshire's SLD map, its floterial House
    # districts, and the population of every loaded plan. Safe to run again: an unchanged
    # district and a stored count are not written twice.
    # shellcheck disable=SC2016 # $1 is the inner sh's argument, expanded there, not here.
    pid="$(detach "$log_dir/census-population.log" flock -n "$census_lock" sh -c \
      '"$1" python -m kestrel_ingest.backfill tiger-cd --year 2026 --congress 120;
       "$1" python -m kestrel_ingest.backfill tiger-sld --year 2026 --state nh;
       "$1" python -m kestrel_ingest.backfill nh-floterial;
       "$1" python -m kestrel_ingest.backfill census-population' \
      sh "$root/infra/worker/run.sh")"
    sleep 2
    if kill -0 "$pid" 2> /dev/null; then
      echo "census population load started (pid $pid) at commit $(git -C "$root" rev-parse --short HEAD)"
    else
      echo "census population load did not start: another run holds $census_lock, or it failed at once"
    fi
    echo "Dispatch census-population-status to follow it."
    ;;
  census-population-status)
    if flock -n "$census_lock" true 2> /dev/null; then
      echo "== census population load: not running"
    else
      echo "== census population load: running"
    fi
    echo "== last 80 lines of $log_dir/census-population.log"
    tail -n 80 "$log_dir/census-population.log" 2> /dev/null || echo "(no log yet)"
    ;;
  text-backfill)
    # Inserts deduplicated job rows and exits; the text worker (cron) works through them at the
    # polite rate. Safe to run again: a version with a text or an open job is skipped.
    "$root/infra/worker/run.sh" python -m kestrel_ingest.text.backfill
    ;;
  text-retry-dead)
    "$root/infra/worker/run.sh" python -m kestrel_ingest.text.backfill --retry-dead
    ;;
  text-sections)
    "$root/infra/worker/run.sh" python -m kestrel_ingest.text.backfill --sections
    ;;
  people-status)
    if flock -n "$people_lock" true 2> /dev/null; then
      echo "== people load: not running"
    else
      echo "== people load: running"
    fi
    echo "== last 80 lines of $log_dir/people.log"
    tail -n 80 "$log_dir/people.log" 2> /dev/null || echo "(no log yet)"
    ;;
  k03-start)
    pid="$(k03_pid)"
    if [ -n "$pid" ]; then
      echo "k03 is already running (pid $pid); dispatch k03-status to follow it"
      exit 0
    fi
    mkdir -p "$state_dir" "$(dirname "$log")"
    # setsid and nohup detach it from the SSH session, and no descriptor stays open on the
    # session, so ssh returns at once. The job writes its own log.
    setsid nohup "$root/infra/worker/jobs/k03-backfill.sh" < /dev/null > /dev/null 2>&1 &
    pid=$!
    sleep 2
    if kill -0 "$pid" 2> /dev/null; then
      echo "k03 started (pid $pid) at commit $(git -C "$root" rev-parse --short HEAD)"
    else
      echo "k03 exited at once; its log:"
    fi
    tail -n 20 "$log" 2> /dev/null || true
    echo "Dispatch k03-status to follow it."
    ;;
  k03-status)
    echo "== status: $(cat "$state_dir/k03.status" 2> /dev/null || echo 'never started')"
    pid="$(k03_pid)"
    if [ -n "$pid" ]; then
      echo "== process: running (pid $pid)"
    else
      echo "== process: not running"
    fi
    if [ -e "$state_dir/k03-done" ]; then
      echo "== k03-done: present; the all-state Open States runs are on"
    else
      echo "== k03-done: absent; only Oregon runs"
    fi
    echo "== disk"
    df -h "$state_dir" / 2> /dev/null || true
    echo "== staging container"
    docker ps --filter name=staging --format '{{.Names}} {{.Status}}' 2> /dev/null || true
    echo "== last 80 lines of $log"
    tail -n 80 "$log" 2> /dev/null || echo "(no log yet)"
    report=""
    for f in "$report_dir"/k03-size-report-*.md; do
      if [ -e "$f" ]; then report="$f"; fi  # dated names: the last one is the newest
    done
    if [ -n "$report" ]; then
      echo "== size report: $report"
      head -c 200000 "$report"
    fi
    ;;
  prior-session-start)
    log="$log_dir/prior-session.log"
    pid="$(detach "$log" flock -n "$prior_session_lock" "$root/infra/worker/run.sh" python -m kestrel_ingest.text.prior_session)"
    echo "started prior-session-backfill (pid $pid); log $log"
    ;;
  prior-session-status)
    log="$log_dir/prior-session.log"
    if flock -n "$prior_session_lock" true 2> /dev/null; then
      echo "prior-session-backfill: not running"
    else
      echo "prior-session-backfill: running"
    fi
    [ -f "$log" ] && tail -n 25 "$log" || echo "(no $log yet)"
    ;;
  hearings-backfill-start)
    log="$log_dir/hearings-backfill.log"
    pid="$(detach "$log" flock -n "$hearings_backfill_lock" bash -c '
      set -uo pipefail
      for f in "'"$root"'/services/ingest/src/kestrel_ingest/adapters"/*/hearings_backfill.py; do
        [ -f "$f" ] || continue
        adapter="$(basename "$(dirname "$f")")"
        echo "== hearings_backfill: $adapter ($(date -u +%FT%TZ))"
        "'"$root/infra/worker/run.sh"'" python -m "kestrel_ingest.adapters.$adapter.hearings_backfill" || echo "warn: $adapter exited $?"
      done
      echo "== hearings_backfill complete ($(date -u +%FT%TZ))"
    ')"
    echo "started hearings-backfill (pid $pid); log $log"
    ;;
  hearings-backfill-status)
    log="$log_dir/hearings-backfill.log"
    if flock -n "$hearings_backfill_lock" true 2> /dev/null; then
      echo "hearings-backfill: not running"
    else
      echo "hearings-backfill: running"
    fi
    [ -f "$log" ] && tail -n 30 "$log" || echo "(no $log yet)"
    ;;
  scrapers-status)
    if [ -e "$state_dir/k03-done" ]; then
      echo "== k03-done: present; every scheduled state runs"
    else
      echo "== k03-done: absent; only Oregon runs"
    fi
    # Presence only: no value is read into a variable or printed.
    echo "== keys in $keys_file"
    # DC keeps its key on file but is not scheduled: robots.txt (decision 0045).
    echo "dc: not scheduled; lims.dccouncil.gov/robots.txt disallows every path"
    for pair in in:INDIANA_API_KEY ny:NEW_YORK_API_KEY va:VA_API_KEY; do
      if [ -r "$keys_file" ] && grep -Eq "^${pair#*:}=[^[:space:]]+\$" "$keys_file"; then
        echo "${pair%%:*}: ${pair#*:} present"
      else
        echo "${pair%%:*}: ${pair#*:} missing; the state is skipped"
      fi
    done
    found=0
    for f in "$log_dir"/openstates-*.log; do
      [ -e "$f" ] || continue
      found=1
      echo "== $(basename "$f") (modified $(date -u -r "$f" +%FT%TZ 2> /dev/null || echo '?'))"
      tail -n 8 "$f"
    done
    [ "$found" = 1 ] || echo "(no Open States logs in $log_dir yet)"
    ;;
  *)
    echo "unknown job: $1" >&2
    usage
    ;;
esac
