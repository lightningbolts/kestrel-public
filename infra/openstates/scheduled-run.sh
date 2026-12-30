#!/usr/bin/env bash
# One scheduled Open States run for one state, from cron on the worker server (K-06):
#   infra/openstates/scheduled-run.sh or bills votes
# The arguments after the state are the Open States scrapers to run (default: bills).
# Washington is never run here: its robots.txt disallows the hosts its scraper needs, and the
# fast adapter (wa-wslws) is the only live Washington source (decision 0014).
# 1. `live due` exits 3 unless a run is due: every 6 hours while the state is in session, daily
#    out of session (spec section 2). Cron calls this hourly; this check sets the pace.
# 2. The scraper image scrapes the state and imports it into os, as kestrel_scraper.
# 3. `live run` stores the scrape output as the raw payload, then writes the changed bills to
#    core with events, as kestrel_normalizer (decision 0014).
# A lock keeps one run per state: a full Washington scrape at one request per second per host
# can take longer than the 6-hour cadence.
#
# A past session, by hand, after a scraper fix lands (decision 0380); never from cron:
#   infra/openstates/scheduled-run.sh mi --session 2023-2024 [scraper ...]
# 1. `live check-session` refuses a session that has not ended (exit 2), before any scrape.
# 2. It waits for the state's lock, so it never runs beside the state's scheduled run.
# 3. The scraper image scrapes that session only (`bills session=2023-2024`, each scraper) and
#    imports it into os.
# 4. `live run --session --backfill` writes it to core as a backfill run: no events, no
#    deliveries (rule 5). The live run then skips the rows it wrote.
# From the scrape until step 4 has saved its watermark (exit 0, or 4 when some bills failed),
# the file .past-session-<abbr> holds the state's scheduled runs back: a scheduled live run
# would otherwise read the past session's rows as news. If step 3 or 4 fails, repeat the
# command; it scrapes again and clears the file when it gets through.
#
# Test overrides: OPENSTATES_WORKER_RUN (infra/worker/run.sh), OPENSTATES_SCRAPER_RUN (the
# docker compose run of the scraper image).
set -euo pipefail
abbr="${1:?usage: scheduled-run.sh <state abbr> [--session <id>] [scraper ...]}"
shift
session=""
if [ "${1:-}" = "--session" ]; then
  session="${2:?usage: scheduled-run.sh <state abbr> --session <id> [scraper ...]}"
  shift 2
fi
if [ "$abbr" = "wa" ]; then
  echo "openstates wa: not run; Washington comes from the fast adapter (decision 0014)" >&2
  exit 2
fi
root="$(cd "$(dirname "$0")/../.." && pwd)"
env_file="${KESTREL_ENV_FILE:-/etc/kestrel/worker.env}"
if [ -r "$env_file" ]; then
  set -a
  # shellcheck disable=SC1090
  . "$env_file"
  set +a
fi
scrape_dir="${OPENSTATES_SCRAPE_DIR:-/var/lib/kestrel/openstates-scrape}"
export OPENSTATES_SCRAPE_DIR="$scrape_dir"
held="$scrape_dir/.past-session-$abbr"

worker_run() {
  if [ -n "${OPENSTATES_WORKER_RUN:-}" ]; then
    "$OPENSTATES_WORKER_RUN" "$@"
  else
    "$root/infra/worker/run.sh" "$@"
  fi
}

scrape() {
  if [ -n "${OPENSTATES_SCRAPER_RUN:-}" ]; then
    "$OPENSTATES_SCRAPER_RUN" "$@"
  else
    KESTREL_UID="$(id -u)" KESTREL_GID="$(id -g)" \
      docker compose -f "$root/infra/docker-compose.worker.yml" run --rm -T openstates-scraper "$@"
  fi
}

if [ -n "$session" ]; then
  worker_run python -m kestrel_ingest.openstates.live check-session --state "$abbr" \
    --session "$session"
  scrapers=("$@")
  if [ "${#scrapers[@]}" -eq 0 ]; then
    scrapers=(bills)
  fi
  # os-update takes each scraper's arguments after its name: bills session=X votes session=X.
  args=()
  for s in "${scrapers[@]}"; do
    args+=("$s" "session=$session")
  done
  exec 9>"$scrape_dir/.lock-$abbr"
  if ! flock -n 9; then
    echo "openstates $abbr: waiting for the state's running scrape to finish"
    flock 9
  fi
  echo "$session" > "$held"
  echo "openstates $abbr $session: past-session scrape started $(date -u +%FT%TZ)"
  scrape "$abbr" "${args[@]}"
  set +e
  worker_run python -m kestrel_ingest.openstates.live run --state "$abbr" \
    --scrape-dir "$scrape_dir/_data/$abbr" --session "$session" --backfill
  rc=$?
  set -e
  if [ "$rc" -eq 0 ] || [ "$rc" -eq 4 ]; then
    rm -f "$held"
  fi
  exit "$rc"
fi

exec 9>"$scrape_dir/.lock-$abbr"
if ! flock -n 9; then
  echo "openstates $abbr: the previous run is still going"
  exit 0
fi
if [ -e "$held" ]; then
  echo "openstates $abbr: held; the past-session backfill of $(cat "$held") did not finish." \
    "Repeat: infra/openstates/scheduled-run.sh $abbr --session $(cat "$held")"
  exit 0
fi

set +e
worker_run python -m kestrel_ingest.openstates.live due --state "$abbr"
due=$?
set -e
if [ "$due" -eq 3 ]; then
  exit 0
elif [ "$due" -ne 0 ]; then
  exit "$due"
fi

echo "openstates $abbr: scrape started $(date -u +%FT%TZ)"
scrape "$abbr" "$@"
worker_run python -m kestrel_ingest.openstates.live run --state "$abbr" \
  --scrape-dir "$scrape_dir/_data/$abbr"
