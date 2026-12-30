#!/usr/bin/env bash
# Runs one worker job only while it holds one of its lane's database slots (K-315, decision 0388),
# for the cron lines on the worker server:
#   flock -n <lock> infra/worker/slot.sh infra/worker/run.sh python -m kestrel_ingest.<module> ...
# A port of the archbox's kc-slot wrapper, which gated every archbox job from 2026-11-27 to the
# move back (decisions 0340 and 0366). Same keys, lanes, defaults, queue, wait and skip message.
#
# Two lanes, so live updates never wait behind catch-up (K-261, decision 0340):
#   catch-up lane <prefix>.1 .. KC_LONG_SLOTS                   (default 2)
#   live lane     the next KC_LIVE_SLOTS slots                   (default 20)
# A job is catch-up when its key (the Python module after -m, else a hash of the command)
# matches KC_CATCHUP_RE: backfills, bill text catch-up (not text people asked for: the text
# worker and the bulk listings; the state text loaders are live, one at a time under a shared
# lock, decision 0800), the Open States load, the daily relinks
# and people jobs, lobbying (PDC and LDA), executive orders, statutes (the RCW), ML, maintenance and one-off
# catch-up scripts. Everything else is live and uses only the live lane, however long its run
# takes.
# A job whose key matches KC_FREE_RE takes no slot (K-288, decision 0366): the long-running
# pollers, which hold one idle connection for an hour and are kept to one each by their own
# flock (alerts, reports, readers' text requests, the text fleet), and the cache warmer, which
# opens no database connection at all. The sub-minute pollers joined them in K-762 (decision
# 0726): the first batch (the House and Senate floor runners, the House schedule runner and New
# Jersey's bill runner), the second batch, thirty-one more runners across thirty jurisdictions,
# the third batch (Congress's BILLSTATUS and votes subcommands and New Jersey's vote runner),
# and the fourth batch (Alabama, Massachusetts's roll calls, North Dakota, Connecticut and
# Georgia). The crontab starts those without this script.
# With KESTREL_POOL_MODE=transaction (decision 0340) a job holds a server connection only
# inside a transaction, so slots no longer stand for pooler connections; the catch-up lane
# stays small because its transactions are long.
#
# No free slot: wait in place (below), then skip this start, say so in the job's log, and exit
# KC_SKIP_EXIT (default 75, "not now").
#
# Paths: the slot files are <KC_SLOT_PREFIX>.N (default /var/lib/kestrel/slot/dbslot.N) and the
# queue is <KC_SLOT_STATE>/queue-lanes (default /var/lib/kestrel/slot). deploy.sh checks the
# directory. A slot is a flock on its file, so a slot is free again the moment its job exits,
# and a reboot frees every slot.
#
# Two workers (decision 0388): when KESTREL_WORKER_DISABLED_FILE (default
# /etc/kestrel/worker.disabled) exists, the job logs "worker disabled on this host" and exits 0
# before it queues or connects.
set -u
disabled="${KESTREL_WORKER_DISABLED_FILE:-/etc/kestrel/worker.disabled}"
if [ -e "$disabled" ]; then
  echo "$(date -u +%FT%TZ) worker disabled on this host ($disabled), skipped"
  exit 0
fi
long_slots="${KC_LONG_SLOTS:-2}"
live_slots="${KC_LIVE_SLOTS:-20}"
catchup_re="${KC_CATCHUP_RE:-^(cmd-|kestrel_ml\.|kestrel_ingest\.(backfill|openstates|pipeline|people|maintenance|backup|maptiles|districts|fiscal|lobbying|orders|statutes)(\.|$)|kestrel_ingest\.text\.(listings|backfill|worker|embeddings)$)}"
free_re="${KC_FREE_RE:-^kestrel_ingest\.(alerts|reports|warm|text\.(requests|fleet)|text\.search_index --jobs|congress\.live (billstatus|votes)|adapters\.(ak_basis|al_alison|az_legservice|co_leg|ct_cga|dc_lims|de_legis|ga_legis|ia_legis|il_ilga|ks_kslegislature|ky_lrc|la_legis|ma_malegislature|md_mgaleg|me_legislature|mi_legislature|mn_legislature|mo_legislature|ms_billstatus|mt_legmt|nc_ncleg|nd_legis|ne_legislature|nj_njleg|ny_nysenate|ok_okhouse|or_olis|pa_palegis|pr_sutra|ri_rilegislature|tx_tlo|us_house_floor|us_schedules|us_senate_floor|us_senate_press|wa_wslws|wi_legis|wv_wvlegis|wy_wyoleg)\.(live|actions|votes)|adapters\.(ar_arkleg|ma_malegislature|nj_njleg)\.bills_live)$}"
state="${KC_SLOT_STATE:-/var/lib/kestrel/slot}"
prefix="${KC_SLOT_PREFIX:-$state/dbslot}"
mkdir -p "$state"
job_key() {
  local prev="" a module="" arg=""
  for a in "$@"; do
    if [ "$prev" = "-m" ]; then
      module="$a"
    elif [ -n "$module" ] && [ -z "$arg" ]; then
      arg="$a"
    fi
    prev="$a"
  done
  if [ -z "$module" ]; then
    printf 'cmd-%s' "$(printf '%s' "$*" | md5sum | cut -c1-12)"
    return
  fi
  # A module with a subcommand keys on both, so KC_FREE_RE frees only the converted subcommands
  # (congress.live billstatus and votes) and leaves votes-backfill on its slot (K-762), and frees
  # the search index's job poller (`--jobs`) but not its backfill (K-900, decision 0803).
  if { [ "$module" = "kestrel_ingest.congress.live" ] || [ "$module" = "kestrel_ingest.text.search_index" ]; } && [ -n "$arg" ]; then
    printf '%s %s' "$module" "$arg"
  else
    printf '%s' "$module"
  fi
}
key=$(job_key "$@")
# A queue entry is per command, not per module (K-288): `congress.live billstatus` and `votes`,
# and the four `fiscal.states_live --source` states share a module, and with one file between
# them each waiter overwrote and deleted the others' place in line. The lane still comes from the
# module, the part before the "@" (K-762 keys Congress on its subcommand too).
qid="$key@$(printf '%s\0' "$@" | md5sum | cut -c1-12)"
lane_of() { if [[ "${1%%@*}" =~ $catchup_re ]]; then echo catchup; else echo live; fi; }
if [[ "$key" =~ $free_re ]]; then
  exec "$@"
fi
kind=$(lane_of "$key")
if [ "$kind" = catchup ]; then
  order=$(seq 1 "$long_slots")
else
  order=$(seq $((long_slots + 1)) $((long_slots + live_slots)))
fi
# Waiting queue: a job that found no slot leaves <state>/queue-lanes/<job> holding the time it
# first waited; each later try touches it, and an entry untouched for KC_QUEUE_LIVE seconds
# (default 600) is dropped. A free slot goes to the jobs of the same lane that have waited
# longest: this job takes one only when there is a free slot in its lane for each waiter of its
# lane that came before it. It waits in place, trying every KC_RETRY seconds (default 15) for up
# to KC_WAIT seconds (default 3000). Waiting holds no database connection; the job's own flock
# keeps one waiter per job.
queue="$state/queue-lanes"; mkdir -p "$queue"
qfile="$queue/$qid"
live_for="${KC_QUEUE_LIVE:-600}"
wait_for="${KC_WAIT:-3000}"
retry="${KC_RETRY:-3}"
began_ms=$(date +%s%3N)
began=$((began_ms / 1000))
my_since=$(cat "$qfile" 2>/dev/null || echo "$began")
fd=""; slot=""
while :; do
  now_ms=$(date +%s%3N)
  now_s=$((now_ms / 1000))
  ahead=0
  for q in "$queue"/*; do
    [ -e "$q" ] && [ "$q" != "$qfile" ] || continue
    seen=$(stat -c %Y "$q" 2>/dev/null || echo 0)
    if [ $((now_s - seen)) -gt "$live_for" ]; then rm -f "$q"; continue; fi
    [ "$(lane_of "$(basename "$q")")" = "$kind" ] || continue
    since=$(cat "$q" 2>/dev/null || echo "$now_s")
    if [ "$since" -lt "$my_since" ]; then ahead=$((ahead + 1)); fi
  done
  free=0
  for i in $order; do
    exec {g}>"$prefix.$i"
    if flock -n "$g"; then
      free=$((free + 1))
      if [ -z "$fd" ] && [ "$free" -gt "$ahead" ]; then fd=$g; slot=$i; continue; fi
    fi
    exec {g}>&-
  done
  [ -n "$fd" ] && break
  [ -s "$qfile" ] || echo "$my_since" >"$qfile"
  touch "$qfile"
  if [ $((now_ms - began_ms)) -ge $((wait_for * 1000)) ]; then
    echo "$(date -u +%FT%TZ) kc-slot: no free $kind-lane database slot after ${wait_for}s ($ahead waiting longer), skipped"
    exit "${KC_SKIP_EXIT:-75}"
  fi
  sleep "$retry"
done
rm -f "$qfile"
export KC_SLOT="$slot"

# The job does not inherit the slot's descriptor, so a process it leaves behind (an Open States
# run that outlasts its pass) never keeps the slot.
"$@" {fd}>&- &
child=$!
trap 'kill -TERM "$child" 2>/dev/null' TERM INT
wait "$child"
rc=$?
# A TERM or INT interrupts the first wait; wait again for the job's own exit status.
while kill -0 "$child" 2>/dev/null; do wait "$child"; rc=$?; done
exit "$rc"
